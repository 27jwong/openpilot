import pytest

from openpilot.cereal import log
from opendbc.car import structs
from opendbc.car.car_helpers import interfaces
from opendbc.car.mazda.interface import HIGHWAY_NON_LINEAR_TORQUE_PARAMS, NON_LINEAR_TORQUE_PARAMS, _siglin_torque
from opendbc.car.mazda.values import CAR
from opendbc.car.vehicle_model import VehicleModel
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque
from openpilot.starpilot.lateral.controller_selection import ControllerMode


def controller(car, mode=ControllerMode.STANDARD):
  cp = interfaces[car].get_non_essential_params(car)
  return LatControlTorque(cp.as_reader(), interfaces[car](cp), .01, controller_mode=mode), VehicleModel(cp)


def torque_for(control, vm, speed, lat_accel, monkeypatch):
  # Pin the PID output so the test sees only the lat-accel -> torque conversion the controller applies.
  monkeypatch.setattr(control.pid, 'update', lambda *args, **kwargs: lat_accel)
  state = structs.CarState()
  state.vEgo = speed
  torque, _, pid_log = control.update(True, state, vm, log.VehicleParameters.new_message(), False, 0.0, False, .45)
  return -torque, pid_log


@pytest.mark.parametrize('lat_accel', (-1.5, -0.4, 0.0, 0.2, 1.0))
def test_cx30_stock_uses_the_town_curve_in_town_and_the_highway_curve_on_the_highway(lat_accel, monkeypatch):
  control, vm = controller(CAR.MAZDA_CX_30)
  town = _siglin_torque(lat_accel, NON_LINEAR_TORQUE_PARAMS[CAR.MAZDA_CX_30])
  highway = _siglin_torque(lat_accel, HIGHWAY_NON_LINEAR_TORQUE_PARAMS[CAR.MAZDA_CX_30])
  assert torque_for(control, vm, 15.0, lat_accel, monkeypatch)[0] == pytest.approx(town, abs=2e-3)
  assert torque_for(control, vm, 30.0, lat_accel, monkeypatch)[0] == pytest.approx(highway, abs=2e-3)
  # halfway through the 20-25 m/s blend
  assert torque_for(control, vm, 22.5, lat_accel, monkeypatch)[0] == pytest.approx((town + highway) / 2, abs=2e-3)


def test_cx30_highway_torque_is_capped_at_full_scale(monkeypatch):
  control, vm = controller(CAR.MAZDA_CX_30)
  # 2.7 m/s^2 is inside the town curve's limits but past full torque on the highway curve
  assert control.pid.pos_limit > 2.7
  torque, _ = torque_for(control, vm, 30.0, 2.7, monkeypatch)
  assert torque == pytest.approx(control.steer_max)


def test_pid_limits_stay_on_the_speed_independent_curve():
  control, _ = controller(CAR.MAZDA_CX_30)
  assert control.pid.pos_limit == control.lateral_accel_from_torque(control.steer_max, control.torque_params)
  assert control.pid.neg_limit == control.lateral_accel_from_torque(-control.steer_max, control.torque_params)


def test_starpilot_controller_and_other_mazdas_keep_one_curve():
  assert controller(CAR.MAZDA_CX_30, ControllerMode.STARPILOT)[0].torque_from_lateral_accel_at_speed is None
  for car in (CAR.MAZDA_3_2019, CAR.MAZDA_CX_30_2023, CAR.MAZDA_CX5_2022):
    assert controller(car)[0].torque_from_lateral_accel_at_speed is None
