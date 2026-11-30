import pytest

from opendbc.car import structs
from opendbc.car.car_helpers import interfaces
from opendbc.car.lateral import FRICTION_THRESHOLD
from opendbc.car.mazda.values import CAR
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque
from openpilot.starpilot.lateral.controller_selection import ControllerMode
from openpilot.starpilot.lateral.generic_torque_policy import GenericTorquePolicy
from openpilot.starpilot.lateral.torque_extension import selected_policy


def controller(car, mode=ControllerMode.STARPILOT):
  cp = interfaces[car].get_non_essential_params(car)
  return LatControlTorque(cp.as_reader(), interfaces[car](cp), .01, controller_mode=mode)


@pytest.mark.parametrize('speed', (0.0, 5.0, 15.0, 25.0, 35.0))
@pytest.mark.parametrize('setpoint', (-1.0, 0.0, 0.1, 1.0))
def test_cx30_starpilot_uses_the_stock_friction_ramp(speed, setpoint):
  control = controller(CAR.MAZDA_CX_30)
  policy = selected_policy(control)
  assert isinstance(policy, GenericTorquePolicy)
  threshold, scale = policy.friction_context(setpoint, .2, .05, speed)
  # the Stock controller's ramp, not StarPilot's shared 0.30
  assert (threshold, scale) == (FRICTION_THRESHOLD, 1.0) == (.20, 1.0)

  state = structs.CarState()
  state.vEgo = speed
  full = control.torque_params.friction * control.torque_params.latAccelFactor
  # full friction feedforward from 0.2 m/s^2 of error (StarPilot's shared ramp needs 0.3)
  assert control.friction(.2, 0.0, threshold, state, setpoint) == pytest.approx(full)
  assert control.friction(-.1, 0.0, threshold, state, setpoint) == pytest.approx(-full / 2)


@pytest.mark.parametrize('car', (CAR.MAZDA_3_2019, CAR.MAZDA_CX_30_2023, CAR.MAZDA_CX5_2022))
def test_other_generic_mazdas_keep_the_starpilot_ramp(car):
  policy = selected_policy(controller(car))
  assert isinstance(policy, GenericTorquePolicy)
  assert policy.friction(.1, .2, 25.0) == (.30, 1.0)


def test_cx30_stock_controller_is_unchanged():
  control = controller(CAR.MAZDA_CX_30, ControllerMode.STANDARD)
  assert selected_policy(control) is None
