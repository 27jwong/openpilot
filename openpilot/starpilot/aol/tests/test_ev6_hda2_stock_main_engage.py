import pytest

from opendbc.car import structs
from opendbc.car.hyundai.tests.test_stock_angle_aol import source_profile
from opendbc.car.hyundai.values import CAR
from openpilot.starpilot.aol.intent import AOL_TOGGLE, AolCardIntent, AolSettings
from openpilot.starpilot.car.hyundai.aol import create_intent
from openpilot.starpilot.car.hyundai.ev6_intent import StockEv6Hda2CardIntent

TICK_NS = 10_000_000


def profile(identity=CAR.KIA_EV6_2025):
  cp = source_profile(identity)
  cp.alternativeExperience = 32
  return cp.as_reader()


class Drive:
  def __init__(self, intent):
    self.intent = intent
    self.now_ns = 1_000_000_000
    self.cruise = False
    self.step()

  def step(self, *buttons, cruise=None, brake=False):
    standard_enabled = self.cruise
    if cruise is not None:
      self.cruise = cruise
    self.now_ns += TICK_NS
    state = structs.CarState(canValid=True, gearShifter=structs.CarState.GearShifter.drive, vEgo=20.0, vEgoRaw=20.0,
                             brakePressed=brake)
    state.cruiseState.available = True
    state.cruiseState.enabled = self.cruise
    state.buttonEvents = [structs.CarState.ButtonEvent(type=button, pressed=pressed) for button, pressed in buttons]
    self.intent.update(state.as_reader(), now_ns=self.now_ns, standard_enabled=standard_enabled)
    return self.intent.allowed_latch, self.intent.pause_lateral

  def press(self, button, *, cruise=None, same_frame=False):
    seen = [self.step((button, True), cruise=cruise if same_frame else None)]
    seen.append(self.step(cruise=cruise))
    seen.append(self.step((button, False)))
    seen.append(self.step())
    return seen


def drive(identity=CAR.KIA_EV6_2025, **settings):
  values = {'enabled': True, 'pause_brake_mps': 0.0, 'lkas_action': 0, 'main_action': 0,
            'distance_actions': (0, 0, 0), 'cancel_actions': (0, 0, 0), **settings}
  return Drive(create_intent(profile(identity), AolSettings(**values)))


def test_profile_owner():
  assert type(drive().intent) is StockEv6Hda2CardIntent
  assert type(drive(CAR.HYUNDAI_IONIQ_5_PE).intent) is AolCardIntent
  assert type(drive(CAR.KIA_EV9).intent) is AolCardIntent


@pytest.mark.parametrize('same_frame', [False, True])
def test_lkas_then_main_engage_keeps_steering(same_frame):
  car = drive()
  assert car.press('lkas')[-1] == (True, False)
  assert all(sample == (True, False) for sample in car.press('mainCruise', cruise=True, same_frame=same_frame))
  assert car.intent.latch_clear_count == 0


@pytest.mark.parametrize('same_frame', [False, True])
def test_main_engage_after_brake_keeps_steering(same_frame):
  car = drive()
  assert car.press('mainCruise', cruise=True, same_frame=same_frame)[-1] == (True, False)
  assert car.step(cruise=False, brake=True) == (True, False)
  assert car.step() == (True, False)
  assert all(sample == (True, False) for sample in car.press('mainCruise', cruise=True, same_frame=same_frame))
  assert car.intent.latch_clear_count == 0


@pytest.mark.parametrize('same_frame', [False, True])
def test_main_while_cruising_still_turns_steering_off(same_frame):
  car = drive()
  assert car.press('mainCruise', cruise=True)[-1] == (True, False)
  assert car.press('mainCruise', cruise=False, same_frame=same_frame)[-1] == (False, True)
  assert car.press('mainCruise', cruise=True)[-1] == (True, False)


def test_lkas_still_toggles_steering():
  car = drive()
  assert car.press('lkas')[-1] == (True, False)
  assert car.press('lkas')[-1] == (False, True)
  assert car.press('mainCruise', cruise=True)[-1] == (True, False)
  assert car.press('lkas')[-1] == (False, True)
  assert car.press('lkas')[-1] == (True, False)


def test_saved_button_bindings_are_unchanged():
  ours = drive(lkas_action=AOL_TOGGLE, default_physical_buttons=False)
  base = Drive(AolCardIntent(ours.intent.settings, explicit_latch=ours.intent.explicit_latch,
                             independent_cruise_buttons=ours.intent.independent_cruise_buttons,
                             preserve_unassigned_cancel=ours.intent.preserve_unassigned_cancel,
                             confirm_main_available=ours.intent.confirm_main_available))
  for car in (ours, base):
    car.seen = car.press('lkas') + car.press('mainCruise', cruise=True) + car.press('mainCruise', cruise=False)
  assert ours.seen == base.seen


def test_other_angle_profile_is_unchanged():
  car = drive(CAR.HYUNDAI_IONIQ_5_PE)
  assert car.press('lkas')[-1] == (True, False)
  assert car.press('mainCruise', cruise=True)[-1] == (False, True)
