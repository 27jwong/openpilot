import pytest

from opendbc.car import gen_empty_fingerprint
from opendbc.car.mazda.interface import CarInterface
from opendbc.car.mazda.values import CAR


@pytest.fixture(scope='module')
def cx30():
  cp = CarInterface.get_params(CAR.MAZDA_CX_30, gen_empty_fingerprint(), [], False, False, False)
  ci = CarInterface(cp)
  return ci.torque_from_lateral_accel(), ci.lateral_accel_from_torque(), cp.lateralTuning.torque


def test_cx30_curve_holds_a_small_right_bias_at_zero(cx30):
  # The drives need about -0.03 of torque to hold zero lateral accel; the old +0.023 pulled left.
  to_torque, _, params = cx30
  assert to_torque(0.0, params) == pytest.approx(-0.02, abs=1e-3)


def test_cx30_curve_keeps_its_shape_and_range(cx30):
  to_torque, to_accel, params = cx30
  # Only the constant moved: the curve is still odd about the constant, and full torque is still reachable both ways.
  for a in (0.1, 0.5, 1.0, 2.0):
    assert to_torque(a, params) + to_torque(-a, params) == pytest.approx(2 * -0.02, abs=1e-6)
  assert to_accel(1.0, params) == pytest.approx(3.090, abs=0.01)
  assert to_accel(-1.0, params) == pytest.approx(-2.904, abs=0.01)
  for t in (-0.8, -0.2, 0.0, 0.3, 0.9):
    assert to_torque(to_accel(t, params), params) == pytest.approx(t, abs=2e-3)


def test_cx30_speed_curve_blends_town_into_highway(cx30):
  to_torque, _, params = cx30
  cp = CarInterface.get_params(CAR.MAZDA_CX_30, gen_empty_fingerprint(), [], False, False, False)
  at_speed = CarInterface(cp).torque_from_lateral_accel_at_speed()
  for a in (-2.0, -0.5, 0.0, 0.3, 1.0):
    town = to_torque(a, params)
    assert at_speed(a, 10.0, params) == pytest.approx(town)
    assert at_speed(a, 20.0, params) == pytest.approx(town)
    highway = at_speed(a, 25.0, params)
    assert at_speed(a, 35.0, params) == pytest.approx(highway)
    assert at_speed(a, 22.5, params) == pytest.approx((town + highway) / 2)
  # the highway curve keeps the centre and adds torque in curves: 0.34 vs 0.215 per m/s^2
  assert at_speed(0.0, 30.0, params) == pytest.approx(-0.02, abs=1e-3)
  assert at_speed(1.0, 30.0, params) - to_torque(1.0, params) == pytest.approx(0.34 - 0.21504, abs=2e-3)


@pytest.mark.parametrize('car', (CAR.MAZDA_3_2019, CAR.MAZDA_CX_30_2023, CAR.MAZDA_CX_50, CAR.MAZDA_CX5_2022))
def test_other_mazdas_have_no_speed_curve(car):
  cp = CarInterface.get_params(car, gen_empty_fingerprint(), [], False, False, False)
  assert CarInterface(cp).torque_from_lateral_accel_at_speed() is None
