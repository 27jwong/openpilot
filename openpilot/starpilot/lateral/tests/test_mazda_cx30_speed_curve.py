import pytest

from openpilot.cereal import log
from opendbc.car import structs
from opendbc.car.car_helpers import interfaces
from opendbc.car.mazda.values import CAR
from opendbc.car.vehicle_model import VehicleModel
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque
from openpilot.starpilot.lateral.controller_selection import ControllerMode


def controller(car, mode=ControllerMode.STANDARD):
  cp = interfaces[car].get_non_essential_params(car)
  return LatControlTorque(cp.as_reader(), interfaces[car](cp), .01, controller_mode=mode), VehicleModel(cp)


def torque_for(control, vm, speed, lat_accel, monkeypatch, roll=0.0):
  # Pin the PID output so the test sees only the lat-accel -> torque conversion the controller applies.
  monkeypatch.setattr(control.pid, 'update', lambda *args, **kwargs: lat_accel)
  state = structs.CarState()
  state.vEgo = speed
  params = log.VehicleParameters.new_message()
  params.roll = roll
  torque, _, pid_log = control.update(True, state, vm, params, False, 0.0, False, .45)
  return -torque, pid_log


@pytest.mark.parametrize('lat_accel', (-1.5, -0.4, 0.0, 0.2, 1.0))
@pytest.mark.parametrize('roll', (0.0, -0.03, 0.04))
def test_cx30_stock_converts_through_the_car_table_with_the_road_roll(lat_accel, roll, monkeypatch):
  control, vm = controller(CAR.MAZDA_CX_30)
  cp = interfaces[CAR.MAZDA_CX_30].get_non_essential_params(CAR.MAZDA_CX_30)
  table = interfaces[CAR.MAZDA_CX_30](cp).torque_from_lateral_accel_at_speed()
  for speed in (8.0, 15.0, 22.5, 30.0):
    expected = table(lat_accel, speed, control.torque_params, roll)
    assert torque_for(control, vm, speed, lat_accel, monkeypatch, roll)[0] == pytest.approx(expected, abs=1e-6)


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
