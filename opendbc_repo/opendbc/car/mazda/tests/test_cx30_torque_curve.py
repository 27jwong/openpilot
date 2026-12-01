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
