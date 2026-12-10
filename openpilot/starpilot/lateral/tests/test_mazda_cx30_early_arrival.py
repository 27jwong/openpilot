import pytest

from openpilot.cereal import log
from opendbc.car import structs
from opendbc.car.car_helpers import interfaces
from opendbc.car.mazda.values import CAR
from opendbc.car.vehicle_model import VehicleModel
from openpilot.selfdrive.controls.lib.latcontrol_torque import EARLY_ARRIVAL_BAND_MAX, EARLY_ARRIVAL_GAP_DEADZONE, LatControlTorque, early_arrival_error
from openpilot.starpilot.lateral.controller_selection import ControllerMode

SPEED = 20.0
LAT_DELAY = 0.45


def controller(car, mode=ControllerMode.STANDARD):
  cp = interfaces[car].get_non_essential_params(car)
  return LatControlTorque(cp.as_reader(), interfaces[car](cp), .01, controller_mode=mode), VehicleModel(cp)


def error_seen_by_pid(car, earlier_lat_accel, now_lat_accel, monkeypatch, mode=ControllerMode.STANDARD):
  """Fill the request buffer with one plan, then switch to another, with the wheel straight (measurement 0).
  Returns the error the PID was handed on the last frame."""
  control, vm = controller(car, mode)
  seen = []
  update = control.pid.update
  monkeypatch.setattr(control.pid, 'update', lambda error, *args, **kwargs: seen.append(error) or update(error, *args, **kwargs))
  state = structs.CarState()
  state.vEgo = SPEED
  params = log.VehicleParameters.new_message()
  for _ in range(150):
    control.update(True, state, vm, params, False, earlier_lat_accel / SPEED**2, False, LAT_DELAY)
  control.update(True, state, vm, params, False, now_lat_accel / SPEED**2, False, LAT_DELAY)
  return seen[-1]


@pytest.mark.parametrize('setpoint, plan, measurement, expected', [
  # setpoint 0.3, plan -0.3: gap 0.6, band 0.5 capped to 0.4, so it runs 0.3 .. -0.1
  (0.3, -0.3, 0.0, 0.0),     # between the delayed setpoint and the band's far edge: on target
  (0.3, -0.3, -0.1, 0.0),    # exactly at the far edge
  (0.3, -0.3, 0.5, -0.2),    # behind the setpoint: same error as today
  (0.3, -0.3, -0.5, 0.4),    # past the band: measured from its far edge (today 0.8)
  # setpoint 0.0, plan 0.3: gap 0.3, band 0.2, so it runs 0.0 .. 0.2
  (0.0, 0.3, 0.15, 0.0),
  (0.0, 0.3, 0.3, -0.1),
  (-1.2, -1.2, -1.0, -0.2),  # steady curve: same error as today
  (0.0, 0.08, 0.05, -0.05),  # gap under the dead zone: same error as today
  (0.0, -1.0, -0.6, 0.2),    # band capped at EARLY_ARRIVAL_BAND_MAX from the setpoint
])
def test_early_arrival_error(setpoint, plan, measurement, expected):
  assert (EARLY_ARRIVAL_GAP_DEADZONE, EARLY_ARRIVAL_BAND_MAX) == pytest.approx((0.1, 0.4))
  assert early_arrival_error(setpoint, plan, measurement) == pytest.approx(expected)


def test_cx30_stock_does_not_pull_back_when_the_wheel_is_between_the_targets(monkeypatch):
  # S-bend switch: the delayed setpoint is still 0.3 one way, the plan already 0.3 the other, the wheel is straight
  assert error_seen_by_pid(CAR.MAZDA_CX_30, 0.3, -0.3, monkeypatch) == pytest.approx(0.0, abs=1e-6)


def test_cx30_stock_steady_curve_error_is_unchanged(monkeypatch):
  assert error_seen_by_pid(CAR.MAZDA_CX_30, 0.5, 0.5, monkeypatch) == pytest.approx(0.5, abs=1e-6)


def test_cx30_stock_still_corrects_lagging_behind(monkeypatch):
  # wheel straight while the plan moves away from zero: error from the delayed setpoint, as before
  assert error_seen_by_pid(CAR.MAZDA_CX_30, 0.3, 0.8, monkeypatch) == pytest.approx(0.3, abs=1e-6)


def test_starpilot_controller_and_other_mazdas_keep_todays_error(monkeypatch):
  assert not controller(CAR.MAZDA_CX_30, ControllerMode.STARPILOT)[0].early_arrival_band
  for car in (CAR.MAZDA_3_2019, CAR.MAZDA_CX_30_2023, CAR.MAZDA_CX5_2022):
    assert not controller(car)[0].early_arrival_band
  assert error_seen_by_pid(CAR.MAZDA_CX_30_2023, 0.3, -0.3, monkeypatch) == pytest.approx(0.3, abs=1e-6)
