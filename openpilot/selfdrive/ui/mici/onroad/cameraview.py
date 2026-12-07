from functools import cache
import numpy as np

from openpilot.cereal.visionipc import VisionStreamType
from openpilot.selfdrive.ui.onroad.cameraview import CameraView as BaseCameraView, color_curve
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.sunnypilot.owner_files import DISPLAY_GAMMA_PATH, DISPLAY_GAMMA_DEFAULT, DISPLAY_GAMMA_MIN, DISPLAY_GAMMA_MAX

# how often the owner's display gamma is re-read from disk (in rendered frames, ~1 s at 20 fps)
DISPLAY_GAMMA_READ_INTERVAL = 20


@cache
def frame_color(engaged: bool, enhance_driver: bool, display_gamma: float = 1.28) -> tuple[np.ndarray, float]:
  """20% more contrast and the display's gamma, 20% saturation when engaged. a driver's face brightened"""
  def curve(c):
    c = np.clip((c - 0.5) * 1.2 + 0.5, 0, 1)
    # Display-only gamma lift: camerad exposes for the model, not for the eye, so the preview looks
    # dark on the device. The owner sets it from the own settings panel (higher = brighter);
    # it replaces upstream's fixed 1.28 and applies engaged and disengaged alike.
    c = c ** (1 / max(display_gamma, 0.1))
    if enhance_driver:
      c = np.clip((c + 0.15 - 0.5) * 0.88 + 0.5, 0, 1)
      c = (c * c * (3 - 2 * c)) ** 0.8
    return c

  saturation = 0.2 if engaged else 1.0
  return color_curve(curve), saturation


def read_display_gamma() -> float:
  """The owner setting from disk, clamped; the default if it was never set or is unreadable."""
  gamma = DISPLAY_GAMMA_DEFAULT
  try:
    with open(DISPLAY_GAMMA_PATH) as f:
      gamma = float(f.read().strip())
  except (OSError, ValueError):
    pass
  # rounded so the frame_color cache stays small (at most ~100 distinct values in range)
  return round(max(DISPLAY_GAMMA_MIN, min(DISPLAY_GAMMA_MAX, gamma)), 2)


class CameraView(BaseCameraView):
  def __init__(self, name: str, stream_type: VisionStreamType):
    super().__init__(name, stream_type)
    self._enhance_driver = stream_type == VisionStreamType.VISION_STREAM_CABIN
    # owner setting, re-read from disk so a change in the settings panel shows up while driving
    self._display_gamma = DISPLAY_GAMMA_DEFAULT
    self._display_gamma_frame = 0

  def _update_display_gamma(self):
    """Pick up a new value from the settings panel about once a second."""
    self._display_gamma_frame += 1
    if self._display_gamma_frame % DISPLAY_GAMMA_READ_INTERVAL == 1:
      self._display_gamma = read_display_gamma()

  def _frame_color(self) -> tuple[np.ndarray, float]:
    self._update_display_gamma()
    return frame_color(ui_state.status != UIStatus.DISENGAGED, self._enhance_driver, self._display_gamma)
