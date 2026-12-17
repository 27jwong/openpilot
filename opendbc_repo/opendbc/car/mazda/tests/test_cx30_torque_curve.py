import numpy as np
import pytest

from opendbc.car import ACCELERATION_DUE_TO_GRAVITY, gen_empty_fingerprint
from opendbc.car.mazda.interface import HIGHWAY_NON_LINEAR_TORQUE_PARAMS, CarInterface, _siglin_torque
from opendbc.car.mazda.values import CAR


@pytest.fixture(scope='module')
def cx30():
  cp = CarInterface.get_params(CAR.MAZDA_CX_30, gen_empty_fingerprint(), [], False, False, False)
  ci = CarInterface(cp)
  return ci.torque_from_lateral_accel(), ci.lateral_accel_from_torque(), cp.lateralTuning.torque


def test_cx30_curve_is_centred_at_zero(cx30):
  # +0.023 left the integrator holding one way on straights, -0.02 the other way; 0.0 centres it.
  to_torque, _, params = cx30
  assert to_torque(0.0, params) == pytest.approx(0.0, abs=1e-3)


def test_cx30_curve_keeps_its_shape_and_range(cx30):
  to_torque, to_accel, params = cx30
  # Only the constant moved: the curve is odd about zero, and full torque is reachable both ways.
  for a in (0.1, 0.5, 1.0, 2.0):
    assert to_torque(a, params) + to_torque(-a, params) == pytest.approx(0.0, abs=1e-6)
  assert to_accel(1.0, params) == pytest.approx(2.996, abs=0.01)
  assert to_accel(-1.0, params) == pytest.approx(-2.996, abs=0.01)
  for t in (-0.8, -0.2, 0.0, 0.3, 0.9):
    assert to_torque(to_accel(t, params), params) == pytest.approx(t, abs=2e-3)


@pytest.fixture(scope='module')
def table():
  cp = CarInterface.get_params(CAR.MAZDA_CX_30, gen_empty_fingerprint(), [], False, False, False)
  return CarInterface(cp).torque_from_lateral_accel_at_speed()


def curves(a, v, params, to_torque):
  # today's town curve, blended into the highway curve between 20 and 25 m/s
  w = min(max((v - 20.0) / 5.0, 0.0), 1.0)
  return (1 - w) * to_torque(a, params) + w * _siglin_torque(a, HIGHWAY_NON_LINEAR_TORQUE_PARAMS[CAR.MAZDA_CX_30])


@pytest.mark.parametrize('v', (5.0, 10.0, 15.0, 22.5, 27.0, 33.0))
def test_cx30_table_rises_and_hands_hard_curves_back_to_the_curves(cx30, table, v):
  to_torque, _, params = cx30
  torques = [table(a, v, params) for a in np.arange(-4.0, 4.01, 0.05)]
  assert np.all(np.diff(torques) >= 0)
  # from 3.0 m/s^2 out, the same torque as the curves, so full torque is still reachable inside the PID's limits
  for a in (-4.0, -3.5, -3.0, 3.0, 3.5, 4.0):
    assert table(a, v, params) == pytest.approx(curves(a, v, params, to_torque), abs=0.02)
  assert table(3.0, v, params) >= 0.99 and table(-3.0, v, params) <= -0.99


def test_cx30_table_stays_near_centre_and_close_to_the_curves(cx30, table):
  to_torque, _, params = cx30
  for v in (6.0, 12.0, 20.0, 30.0):
    assert abs(table(0.0, v, params)) < 0.06
    for a in (-2.0, -1.0, -0.4, 0.4, 1.0, 2.0):
      assert table(a, v, params) == pytest.approx(curves(a, v, params, to_torque), abs=0.15)


@pytest.mark.parametrize('v, share', ((3.0, 0.2), (6.0, 0.2), (15.0, 0.5), (21.0, 0.65), (27.0, 0.8), (35.0, 0.8)))
def test_cx30_table_uses_only_part_of_the_roll_correction(cx30, table, v, share):
  _, _, params = cx30
  roll = 0.03  # rad, ~1.7 degrees
  # The controller already took off the full correction (9.81 * roll); the table gives back what the car doesn't need.
  give_back = (1 - share) * ACCELERATION_DUE_TO_GRAVITY * roll
  for a in (-1.0, 0.0, 0.5):
    assert table(a, v, params, roll) == pytest.approx(table(a + give_back, v, params), abs=1e-9)
  assert table(0.5, v, params) == table(0.5, v, params, 0.0)


@pytest.mark.parametrize('car', (CAR.MAZDA_3_2019, CAR.MAZDA_CX_30_2023, CAR.MAZDA_CX_50, CAR.MAZDA_CX5_2022))
def test_other_mazdas_have_no_speed_curve(car):
  cp = CarInterface.get_params(car, gen_empty_fingerprint(), [], False, False, False)
  assert CarInterface(cp).torque_from_lateral_accel_at_speed() is None
