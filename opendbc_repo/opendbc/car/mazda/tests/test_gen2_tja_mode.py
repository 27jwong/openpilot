"""CX-30 (GEN2) traffic jam assist: the TJA button selects a cruise state of its own (steering-wheel icon on the HUD).

Frames are the CX-30's own, route 00000396--5e2d5f46b7 segment 26: with cruise engaged a TJA press took CRUZE_STATE
TJA_MODE 0 -> 1 -> 2, and a cruise main press took it back to 0 with cruise still engaged."""
import pytest

from opendbc.can import CANPacker
from opendbc.car import gen_empty_fingerprint
from opendbc.car.mazda.interface import CarInterface
from opendbc.car.mazda.values import CAR

NORMAL = "21 00 00 4b 88 0c 00 00"
TJA_STEP = "21 00 00 4b 88 1c 00 00"  # 0.5 s after the press
TJA = "21 00 00 4b 88 2c 00 00"       # a second later, until the main press
BTN_IDLE = "c0 00 c0 00 00 04"


def read(*cruze_states):
  ci = CarInterface(CarInterface.get_params(CAR.MAZDA_CX_30, gen_empty_fingerprint(), [], False, False, False))
  seen = []
  # The parser takes nothing from the first update; one normal frame first.
  for tick, frame in enumerate((NORMAL, *cruze_states), 1):
    ci.update([(tick * 10_000_000, [(0x44A, bytes.fromhex(frame), 0)])])
    seen.append((ci.CS.tja_mode, int(ci.CS.cp.vl["CRUZE_STATE"]["CRZ_STATE"])))
  return seen[1:]


def test_logged_tja_sequence():
  # CRZ_STATE 2 (engaged) throughout: TJA is a cruise state of its own, not a disengagement.
  assert read(NORMAL, TJA_STEP, TJA, NORMAL) == [(0, 2), (1, 2), (2, 2), (0, 2)]


@pytest.mark.parametrize('signal, pressed', (
  ('MODE_LKAS', "c0 08 c0 00 00 04"),  # the TJA button, 12.4 s
  ('MODE_ACC', "c0 20 c0 00 00 04"),   # the cruise main button back to normal cruise, 22.9 s
))
def test_button_bits_match_the_logged_frames(signal, pressed):
  logged = bytes(a ^ b for a, b in zip(bytes.fromhex(pressed), bytes.fromhex(BTN_IDLE), strict=True))
  packed = CANPacker('mazda_2019').make_can_msg('CRZ_BTNS', 0, {signal: 1})[1][:6]
  assert logged == packed and bin(int.from_bytes(packed, 'big')).count('1') == 1


def test_tja_mode_is_the_only_difference_in_the_logged_frames():
  packer = CANPacker('mazda_2019')
  for frame, mode in ((TJA_STEP, 1), (TJA, 2)):
    logged = bytes(a ^ b for a, b in zip(bytes.fromhex(frame), bytes.fromhex(NORMAL), strict=True))
    assert logged == packer.make_can_msg('CRUZE_STATE', 0, {'TJA_MODE': mode})[1]
