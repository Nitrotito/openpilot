"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A small dot in the top right corner that says, at a glance, whether the GPS fix
is good enough to trust. It started in the top left (2026-09-17) and moved on
2026-09-19: the top left is where the mici HUD draws the MAX set-speed box
(hud_renderer._draw_set_speed anchors at rect.x, rect.y), so the dot sat on top
of it. The top right is the only free corner: the steering wheel is bottom left,
the model-source icon is bottom right, and the right blind-spot icon starts
100 px below the top edge, well clear of this dot.

The device does not publish a boolean "signal ok", it publishes a horizontal
accuracy in metres, so the dot has to draw a line somewhere: that line is
GOOD_ACCURACY / FAIR_ACCURACY below.

The dot is always drawn while onroad. That is deliberate: a dot that disappears
on a bad fix looks exactly like a dot that is broken, and the owner would have
no way to tell the two apart.

2026-10-04 (Zoltan, tg 10563): while engaged the dot grows into a badge with the
speed the planner is actually aiming for (longitudinalPlanSP.vTarget) in it, and
the badge colour is the same GPS colour as before. On that day the map curve
controller held the car at 96 km/h with the cruise set to 130 and no GPS fix, and
nothing on the screen said so. A dark badge with a number lower than the set speed
now says exactly that. Disengaged, it is the plain dot again.

2026-10-07 (Zoltan, tg 11772): on the road the badge was too small and the white
number on green/amber was unreadable. It is now drawn like a speed limit sign:
a white disc with a thick ring in the GPS colour and a bold black number, half
again as large. The top margin shrinks so the badge still ends at y = 100, above
the right blind-spot icon.

2026-10-26 (Zoltan, tg 17313): the badge showed 49 while the dash showed 50. The
planner target already carries the owner's cruise speed offset (/data/cruise_speed_offset,
-1 km/h, because the Tesla dash reads about 1 km/h above true speed), so vTarget is
the true speed and the dash the true speed plus one. The badge now takes the offset
back out and shows the number the dash will show at that speed.

2026-11-22 (Zoltan, tg 23718/23720, variant A): the map speed limit is shown as a
second, smaller sign with a red ring (a real speed limit sign) that sits in the lower
left edge of the badge. The mici HUD has no speed limit sign of its own (the tici
SpeedLimitRenderer is not on this screen), and there is no room for one more full size
icon. The small sign only shows while the speed limit resolver has a valid limit and
the planner is alive (a dead plannerd must not leave a stale limit on screen), and it
shows engaged or not, in the same place. It is the limit the resolver settled on
(SpeedLimitPolicy combined on this car: the lower of car and map, and the car gives
none, so in practice the map), a legal limit, so the cruise speed offset is NOT taken
out of it. It ends at y = 100 like the badge.
"""
import raylib_nb as rl

from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.sunnypilot.onroad.developer_ui.elements import GpsInfoElement
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.sunnypilot.owner_files import CRUISE_SPEED_OFFSET_PATH, CRUISE_SPEED_OFFSET_LIMIT

# Distance from the top RIGHT corner of the camera view, in pixels.
# MARGIN_X is measured from the right edge, MARGIN_Y from the top edge.
MARGIN_X = 28
MARGIN_Y = 28
RADIUS = 9

# Target speed badge (engaged only), drawn like a speed limit sign. It ends at
# y = BADGE_MARGIN_Y + 2 * BADGE_RADIUS + 2 = 100, where the right blind-spot icon starts.
BADGE_RADIUS = 44
BADGE_MARGIN_Y = 10
BADGE_RING = 8
BADGE_FONT_SIZE = 50
# Above this the planner has no target of its own (V_CRUISE_UNSET is 255 km/h).
MAX_SHOWN_KPH = 200.
# The offset file is re-read this often (UI frames); the planner reads it every few seconds too.
OFFSET_REFRESH_FRAMES = 100

# Horizontal accuracy thresholds, in metres (Zoltan's call, 2026-09-17).
GOOD_ACCURACY = 5.0
FAIR_ACCURACY = 20.0

# Map speed limit sign: a smaller real sign in the lower left edge of the badge.
# Its centre is measured from the badge centre; its bottom is at
# BADGE_MARGIN_Y + BADGE_RADIUS + LIMIT_DY + LIMIT_RADIUS + 2 = 100, above the blind-spot icon.
LIMIT_RADIUS = 25
LIMIT_RING = 4
LIMIT_FONT_SIZE = 26
LIMIT_DX = -52
LIMIT_DY = 19

GREEN = rl.Color(0, 200, 90, 255)
AMBER = rl.Color(235, 170, 0, 255)
DARK = rl.Color(70, 70, 70, 180)
LIMIT_RED = rl.Color(220, 20, 20, 255)


class GpsSignalDot:
  """Top right corner dot: green = good fix, amber = usable, dark = do not trust."""

  def __init__(self):
    self._color: rl.Color = DARK
    self._target_text: str = ""
    self._limit_text: str = ""
    self._font: rl.Font | None = None
    self._offset: float = 0.
    self._frame: int = 0

  def update(self) -> None:
    if self._frame % OFFSET_REFRESH_FRAMES == 0:
      self._offset = self._read_offset()
    self._frame += 1
    self._color = self._color_for(self._accuracy())
    self._target_text = self._target_speed_text(self._offset)
    self._limit_text = self._speed_limit_text()

  @staticmethod
  def _speed_limit_text() -> str:
    """The map speed limit in display units while the resolver has a valid one, or ""."""
    try:
      if not ui_state.sm.alive['longitudinalPlanSP']:
        return ""
      resolver = ui_state.sm['longitudinalPlanSP'].speedLimit.resolver
      if not resolver.speedLimitValid:
        return ""
      limit_ms = float(resolver.speedLimit)
    except (KeyError, AttributeError, TypeError):
      return ""
    kph = limit_ms * CV.MS_TO_KPH
    if not 0. < kph < MAX_SHOWN_KPH:
      return ""
    shown = kph if ui_state.is_metric else kph * CV.KPH_TO_MPH
    return str(round(shown))

  @staticmethod
  def _read_offset() -> float:
    """The owner's cruise speed offset in display units, clamped like the planner does. 0 on any problem."""
    try:
      with open(CRUISE_SPEED_OFFSET_PATH) as f:
        raw = float(f.read().strip())
    except (OSError, ValueError):
      return 0.
    return max(-CRUISE_SPEED_OFFSET_LIMIT, min(CRUISE_SPEED_OFFSET_LIMIT, raw))

  @staticmethod
  def _target_speed_text(offset: float = 0.) -> str:
    """The planner's target speed while engaged, or "" when there is nothing to show."""
    sm = ui_state.sm
    try:
      if not sm['selfdriveState'].enabled:
        return ""
      v_target = float(sm['longitudinalPlanSP'].vTarget)
    except (KeyError, AttributeError):
      return ""
    kph = v_target * CV.MS_TO_KPH
    if not 0. < kph < MAX_SHOWN_KPH:
      return ""
    # The offset is in display units, so it comes out after the unit conversion.
    shown = (kph if ui_state.is_metric else kph * CV.KPH_TO_MPH) - offset
    return str(round(shown)) if shown > 0. else ""

  def _accuracy(self) -> float:
    """Horizontal accuracy in metres, or -1.0 when there is no usable fix."""
    sm = ui_state.sm
    gps_data, valid = GpsInfoElement.get_gps_data(sm)
    if not valid or gps_data is None:
      return -1.0
    if not getattr(gps_data, 'hasFix', True):
      # a valid packet without a fix still carries a stale accuracy; do not show it as usable
      return -1.0

    accuracy = float(getattr(gps_data, 'horizontalAccuracy', 0.0) or 0.0)
    if accuracy <= 0.0:
      # The legacy gpsLocation packet does not always carry a meaningful
      # accuracy; the developer UI has the same caveat. Treat it as "present,
      # quality unknown" rather than claiming a good fix we cannot prove.
      return FAIR_ACCURACY
    return accuracy

  @staticmethod
  def _color_for(accuracy: float) -> rl.Color:
    if accuracy < 0.0:
      return DARK
    if accuracy <= GOOD_ACCURACY:
      return GREEN
    if accuracy <= FAIR_ACCURACY:
      return AMBER
    return DARK

  def render(self, rect: rl.Rectangle) -> None:
    badge = bool(self._target_text)
    radius = BADGE_RADIUS if badge else RADIUS
    margin_y = BADGE_MARGIN_Y if badge else MARGIN_Y
    center = rl.Vector2(int(rect.x + rect.width - MARGIN_X - radius), int(rect.y + margin_y + radius))
    if badge:
      # Speed limit sign look: the GPS colour stays as the ring, the inside is white.
      self._draw_sign(center, radius, BADGE_RING, self._color, self._target_text, BADGE_FONT_SIZE)
    else:
      # A dark ring under the dot keeps it readable over a bright road.
      rl.draw_circle_v(center, radius + 2, rl.Color(0, 0, 0, 120))
      rl.draw_circle_v(center, radius, self._color)

    if self._limit_text:
      # Placed from the badge centre, so it stays put when the badge shrinks back to the dot.
      badge_center_x = rect.x + rect.width - MARGIN_X - BADGE_RADIUS
      badge_center_y = rect.y + BADGE_MARGIN_Y + BADGE_RADIUS
      limit_center = rl.Vector2(int(badge_center_x + LIMIT_DX), int(badge_center_y + LIMIT_DY))
      self._draw_sign(limit_center, LIMIT_RADIUS, LIMIT_RING, LIMIT_RED, self._limit_text, LIMIT_FONT_SIZE)

  def _draw_sign(self, center: rl.Vector2, radius: int, ring: int, ring_color: rl.Color, text: str, font_size: int) -> None:
    """A round sign: dark outline, coloured ring, white inside, bold black number."""
    rl.draw_circle_v(center, radius + 2, rl.Color(0, 0, 0, 120))
    rl.draw_circle_v(center, radius, ring_color)
    rl.draw_circle_v(center, radius - ring, rl.WHITE)

    if self._font is None:
      self._font = gui_app.font(FontWeight.BOLD)
    size = measure_text_cached(self._font, text, font_size)
    # Three digits (100+) do not fit the white inside at full size; shrink just enough.
    max_width = 2 * (radius - ring) - 8
    if size.x > max_width:
      font_size = int(font_size * max_width / size.x)
      size = measure_text_cached(self._font, text, font_size)
    pos = rl.Vector2(center.x - size.x / 2, center.y - size.y / 2)
    rl.draw_text_ex(self._font, text, pos, font_size, 0, rl.BLACK)
