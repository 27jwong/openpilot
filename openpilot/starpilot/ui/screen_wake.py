"""Driving conditions that wake a sleeping screen, each chosen in Custom Display Settings."""

from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL

# Braking ends openpilot's control, and the UI can see that before it sees the pedal.
TAKEOVER_WINDOW = 0.5  # s


class ScreenWake:
  def __init__(self):
    self._confidence = FirstOrderFilter(1.0, 0.5, DT_MDL, initialized=False)  # smoothed like the confidence ball
    self._steered_at = self._drove_at = float("-inf")

  def update(self, ui, preferences, now: float) -> bool:
    """Whether a chosen condition wants the screen on now. Call every frame: it follows who was in control."""
    sm = ui.sm

    def fresh(service):
      return sm[service] if sm.valid.get(service, False) and sm.alive.get(service, False) else None

    car, control, drive, model = fresh("carState"), fresh("carControl"), fresh("selfdriveState"), fresh("modelV2")
    steering = control is not None and control.latActive
    if steering:
      self._steered_at = now
    if (control is not None and control.longActive or
        drive is not None and drive.state == log.SelfdriveState.OpenpilotState.overriding or
        car is not None and car.cruiseState.enabled and not ui.has_longitudinal_control):
      self._drove_at = now

    if model is not None and sm.updated["modelV2"]:
      predictions = model.meta.disengagePredictions
      confidence = (1 - max(predictions.brakeDisengageProbs or [1])) * (1 - max(predictions.steerOverrideProbs or [1]))
      if 0 <= confidence <= 1:  # not NaN, which would never leave the filter
        self._confidence.update(confidence)
    if (model is not None and self._confidence.initialized and (steering or drive is not None and drive.enabled) and
        self._confidence.x < preferences.wake_confidence / 100):
      return True

    if car is None:
      return False
    speed = max(car.vEgoCluster or car.vEgo, 0.0) * (CV.MS_TO_KPH if ui.is_metric else CV.MS_TO_MPH)
    return bool(speed < preferences.wake_speed or
                preferences.wake_turn_signal and (car.leftBlinker or car.rightBlinker) or
                preferences.wake_steering and car.steeringPressed and now - self._steered_at < TAKEOVER_WINDOW or
                preferences.wake_pedals and (car.gasPressed or car.brakePressed or car.regenBraking) and now - self._drove_at < TAKEOVER_WINDOW)
