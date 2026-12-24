"""Wake conditions on real message shapes."""
from types import SimpleNamespace

import pytest

from openpilot.cereal import messaging
from openpilot.starpilot.ui.display_preferences import NO_EFFECT, TURN_OFF, TURN_ON, DisplayPreferences
from openpilot.starpilot.ui.screen_wake import TAKEOVER_WINDOW, ScreenWake

SERVICES = ("carState", "carControl", "selfdriveState", "modelV2")
MPH = 0.44704


class Drive:
  """A drive at 45 mph with a confident model and nobody touching anything."""

  def __init__(self, *, metric=False, long=True, **chosen):
    self.sm = type("Messages", (dict,), {})({name: getattr(messaging.new_message(name), name) for name in SERVICES})
    self.sm.valid, self.sm.alive, self.sm.updated = (dict.fromkeys(SERVICES, True) for _ in range(3))
    self.ui = SimpleNamespace(sm=self.sm, is_metric=metric, has_longitudinal_control=long)
    self.preferences = DisplayPreferences(**chosen)
    self.wake = ScreenWake()
    self.now = 0.0
    self.car, self.control, self.drive = self.sm["carState"], self.sm["carControl"], self.sm["selfdriveState"]
    self.car.vEgo = 45 * MPH
    self.confidence(0.9)

  def engage(self, lateral=True, longitudinal=True):
    self.control.latActive, self.control.longActive = lateral, longitudinal
    self.drive.enabled = longitudinal
    self.drive.state = "enabled" if longitudinal else "disabled"

  def confidence(self, brake, steer=1.0):
    predictions = self.sm["modelV2"].meta.disengagePredictions
    predictions.brakeDisengageProbs, predictions.steerOverrideProbs = [0.0, 1 - brake], [0.0, 1 - steer]

  def step(self, seconds=0.05, **events):
    """What the conditions ask of the screen at the end."""
    action = NO_EFFECT
    for _ in range(max(1, round(seconds / 0.05))):
      self.now += 0.05
      action = self.wake.update(self.ui, self.preferences, self.now, **events)
    return action


ALL = {"wake_steering": True, "wake_pedals": True, "wake_turn_signal": True,
       "wake_confidence_action": True, "wake_confidence": 20, "wake_speed_action": True, "wake_speed": 20}


def test_nothing_wakes_an_uneventful_drive():
  drive = Drive(**ALL)
  assert not drive.step()
  drive.engage()
  assert not drive.step(5)


@pytest.mark.parametrize("side", ["leftBlinker", "rightBlinker"])
def test_turn_signal(side):
  drive = Drive(wake_turn_signal=True)
  setattr(drive.car, side, True)
  assert drive.step()
  setattr(drive.car, side, False)
  assert not drive.step()


def test_steering_counts_only_against_openpilot():
  drive = Drive(wake_steering=True)
  drive.car.steeringPressed = True
  assert not drive.step(1)  # Driving by hand.
  drive.engage(longitudinal=False)  # Always On Lateral.
  assert drive.step(10)
  drive.car.steeringPressed = False
  assert not drive.step()


@pytest.mark.parametrize("pedal", ["gasPressed", "brakePressed", "regenBraking"])
def test_pedals_count_only_against_speed_control(pedal):
  drive = Drive(wake_pedals=True)
  setattr(drive.car, pedal, True)
  assert not drive.step(1)
  drive.engage(longitudinal=False)
  assert not drive.step(1)  # Always On Lateral leaves the pedals to the driver.
  drive.engage()
  assert drive.step()


def test_a_held_gas_override_keeps_waking():
  drive = Drive(wake_pedals=True)
  drive.engage()
  drive.step()
  drive.car.gasPressed, drive.control.longActive, drive.drive.state = True, False, "overriding"
  assert drive.step(10)


def test_steering_seen_just_after_openpilot_let_go_still_wakes_once():
  drive = Drive(wake_steering=True)
  drive.engage()
  drive.step()
  drive.engage(lateral=False, longitudinal=False)
  drive.step(0.1)
  drive.car.steeringPressed = True
  assert drive.step()
  assert not drive.step(TAKEOVER_WINDOW)


def test_a_brake_seen_just_after_it_ended_control_still_wakes_once():
  drive = Drive(wake_pedals=True)
  drive.engage()
  drive.step()
  drive.engage(lateral=False, longitudinal=False)
  drive.step(0.1)
  drive.car.brakePressed = True
  assert drive.step()
  assert not drive.step(TAKEOVER_WINDOW)  # Then it is ordinary braking.


@pytest.mark.parametrize("long", [False, True])
def test_the_cars_own_cruise_counts_when_it_controls_speed(long):
  drive = Drive(wake_pedals=True, long=long)
  drive.car.cruiseState.enabled = drive.car.gasPressed = True
  assert bool(drive.step()) is not long


def test_speed_uses_the_dash_speed_in_the_drivers_unit():
  drive = Drive(wake_speed_action=TURN_ON, wake_speed=20)
  drive.car.vEgo = 19 * MPH
  assert drive.step()
  drive.car.vEgoCluster = 21 * MPH
  assert not drive.step()
  drive.ui.is_metric = True  # 21 mph is 34 km/h.
  assert not drive.step()
  drive.car.vEgoCluster = 19 / 3.6
  assert drive.step()


def test_a_condition_with_no_effect_never_wakes():
  drive = Drive(wake_turn_signal=True)
  drive.engage()
  drive.car.vEgo = -0.01
  drive.confidence(0.0)
  assert not drive.step(5)


def test_low_confidence_needs_to_last_and_openpilot_to_be_driving():
  drive = Drive(wake_confidence_action=TURN_ON, wake_confidence=20)
  drive.confidence(0.05)
  assert not drive.step(5)
  drive.engage(longitudinal=False)
  assert drive.step()
  drive.confidence(0.9)
  assert not drive.step(2)
  drive.confidence(0.0)
  assert not drive.step(0.1)  # One bad moment is not a wake.
  assert drive.step(2)
  drive.confidence(0.5, 0.3)  # The two chances multiply, as in the ball.
  assert drive.step(5)


def test_confidence_moves_once_per_model_message():
  drive = Drive(wake_confidence_action=TURN_ON, wake_confidence=20)
  drive.engage()
  drive.step()
  drive.confidence(0.0)
  drive.sm.updated["modelV2"] = False  # The UI can draw several frames for each one.
  assert not drive.step(3)
  drive.sm.updated["modelV2"] = True
  assert drive.step(3)


def test_confidence_filter_survives_a_broken_model_message():
  drive = Drive(wake_confidence_action=TURN_ON, wake_confidence=20)
  drive.engage()
  drive.step()
  drive.sm["modelV2"].meta.disengagePredictions.brakeDisengageProbs = [float("nan"), 0.0]
  assert not drive.step()
  drive.confidence(0.0)
  assert drive.step(3)


@pytest.mark.parametrize("field", ["valid", "alive"])
def test_stale_messages_never_wake(field):
  drive = Drive(**ALL)
  drive.engage()
  drive.car.leftBlinker = drive.car.steeringPressed = drive.car.gasPressed = True
  drive.car.vEgo = 0.0
  drive.confidence(0.0)
  getattr(drive.sm, field).update(dict.fromkeys(SERVICES, False))
  assert not drive.step(3)
  getattr(drive.sm, field).clear()  # Before the first message.
  assert not drive.step()


@pytest.mark.parametrize("name", ["wake_engagement", "wake_alerts"])
def test_engagement_and_alerts_act_when_they_change(name):
  event = {"wake_engagement": "engagement", "wake_alerts": "alert"}[name]
  other = {"engagement": "alert", "alert": "engagement"}[event]
  for action in (TURN_ON, TURN_OFF):
    drive = Drive(**{name: action})
    assert drive.step(**{other: True}) == NO_EFFECT
    assert drive.step(**{event: True}) == action
    assert drive.step() == NO_EFFECT


@pytest.mark.parametrize("name", ["wake_turn_signal", "wake_steering", "wake_pedals", "wake_confidence_action", "wake_speed_action"])
def test_turning_off_happens_once_each_time_a_condition_starts(name):
  drive = Drive(**{name: TURN_OFF})
  drive.engage()
  def set_condition(on):
    drive.car.leftBlinker = drive.car.steeringPressed = drive.car.gasPressed = on
    drive.car.vEgo = 0.0 if on else 45 * MPH
    drive.confidence(0.0 if on else 0.9)
  for _ in range(2):
    assert drive.step(3) == NO_EFFECT
    set_condition(True)
    assert [drive.step() for _ in range(60)].count(TURN_OFF) == 1
    set_condition(False)
  drive.step(3)
  set_condition(True)
  drive.step(3)
  drive.wake.reset()  # Still slow when the next drive starts.
  assert drive.step() == TURN_OFF


def test_turning_on_beats_turning_off():
  drive = Drive(wake_turn_signal=TURN_ON, wake_speed_action=TURN_OFF)
  drive.car.leftBlinker = True
  assert drive.step() == TURN_ON
  drive.car.vEgo = 0.0
  assert drive.step() == TURN_ON
  drive.car.leftBlinker = False
  assert drive.step(1) == NO_EFFECT  # The usual timer turns it off from here.
