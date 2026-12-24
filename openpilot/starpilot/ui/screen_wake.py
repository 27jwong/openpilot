"""Driving conditions that turn the on-road screen on or off, each chosen in Custom Display Settings."""

from openpilot.cereal import log
from openpilot.common.constants import CV
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.realtime import DT_MDL
from openpilot.starpilot.ui.display_preferences import NO_EFFECT, TURN_OFF, TURN_ON

# Braking ends openpilot's control, and the UI can see that before it sees the pedal.
TAKEOVER_WINDOW = 0.5  # s


class ScreenWake:
  def __init__(self):
    self._confidence = FirstOrderFilter(1.0, 0.5, DT_MDL, initialized=False)  # smoothed like the confidence ball
    self._steered_at = self._drove_at = float("-inf")
    self._held: set[str] = set()

  def reset(self) -> None:
    """The next drive's conditions all count as new."""
    self._held.clear()

  def update(self, ui, preferences, now: float, *, engagement: bool = False, alert: bool = False) -> int:
    """What the chosen conditions do to the screen now. Call every frame: it follows who was in control.

    TURN_ON lasts as long as its condition and wins. TURN_OFF happens once, as its condition starts,
    so a tap or another condition can still light the screen.
    """
    held = {name for name, active in self._conditions(ui, preferences, now, engagement, alert).items() if active}
    began, self._held = held - self._held, held
    if any(getattr(preferences, name) == TURN_ON for name in held):
      return TURN_ON
    return TURN_OFF if any(getattr(preferences, name) == TURN_OFF for name in began) else NO_EFFECT

  def _conditions(self, ui, preferences, now: float, engagement: bool, alert: bool) -> dict[str, bool]:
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
    conditions = {
      "wake_engagement": engagement,
      "wake_alerts": alert,
      "wake_confidence_action": (model is not None and self._confidence.initialized and (steering or drive is not None and drive.enabled) and
                                 self._confidence.x < preferences.wake_confidence / 100),
    }
    if car is not None:
      speed = max(car.vEgoCluster or car.vEgo, 0.0) * (CV.MS_TO_KPH if ui.is_metric else CV.MS_TO_MPH)
      conditions |= {
        "wake_speed_action": speed < preferences.wake_speed,
        "wake_turn_signal": car.leftBlinker or car.rightBlinker,
        "wake_steering": car.steeringPressed and now - self._steered_at < TAKEOVER_WINDOW,
        "wake_pedals": (car.gasPressed or car.brakePressed or car.regenBraking) and now - self._drove_at < TAKEOVER_WINDOW,
      }
    return conditions
