"""CX-30 (GEN2) blended ACC: carOutput carries the accel the car was sent, stock MRCC share included."""
from types import SimpleNamespace

import pytest

from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.mazda.carcontroller import ACCEL_CMD_SCALE
from opendbc.car.mazda.interface import CarInterface
from opendbc.car.mazda.values import CAR

LongCtrlState = structs.CarControl.Actuators.LongControlState

# a speed where MRCC drives unless something asks for openpilot
CRUISING = 20.
STOCK = 2000 - 0.4 * ACCEL_CMD_SCALE


class Drive:
  """The blended controller fed a minimal CS."""
  def __init__(self):
    ci = CarInterface(CarInterface.get_params(CAR.MAZDA_CX_30, gen_empty_fingerprint(), [], False, False, False))
    ci.CC.blended_acc = True
    self.cc = ci.CC

  def step(self, v_ego, state, accel, stock=STOCK, experimental=False, acc_enabled=1):
    CC = structs.CarControl(longActive=True)
    CC.actuators.accel = accel
    CC.actuators.longControlState = state
    CS = SimpleNamespace(
      out=SimpleNamespace(vEgo=v_ego, standstill=v_ego < 0.1, steeringTorque=0., gasPressed=False),
      acc={"ACCEL_CMD": stock, "ACC_ENABLED": acc_enabled, "RESUME": 0, "HOLD": 1},
      distance_setting=3, cam_lkas=0,
      # a lead far enough out and pulling away that the lead trigger does not ask for openpilot
      openpilot_lead_status=True, openpilot_lead_d_rel=60., openpilot_lead_v_rel=1.,
      openpilot_experimental_mode=experimental)
    self.actuators, _ = self.cc.update(CC.as_reader(), CS, 0)
    return CS.acc["ACCEL_CMD"]


def test_stock_command_is_reported_while_mrcc_drives():
  d = Drive()
  for _ in range(100):
    sent = d.step(CRUISING, LongCtrlState.pid, -1.0, stock=STOCK)
  assert d.cc.blend_coeff == 0. and sent == STOCK
  assert d.actuators.accel == pytest.approx((STOCK - 2000) / ACCEL_CMD_SCALE)


def test_openpilot_command_is_reported_once_blended_in():
  d = Drive()
  # experimental mode hands over; the crossfade takes well under 2 s at 1 m/s
  for _ in range(200):
    d.step(1.0, LongCtrlState.pid, 1.0, experimental=True)
  assert d.cc.blend_coeff == 1.
  assert d.actuators.accel == pytest.approx(1.0)


def test_nothing_is_claimed_before_mrcc_engages():
  # stock reads a 4000 sentinel until MRCC engages; carOutput keeps openpilot's own request
  d = Drive()
  d.step(CRUISING, LongCtrlState.pid, -1.0, stock=4000, acc_enabled=0)
  assert d.actuators.accel == pytest.approx(-1.0)
