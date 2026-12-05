"""Faster Lead Takeoff on the CX-30 (Mazda GEN2): leave a stop without an acceleration pulse.

Faster Lead Takeoff's breakaway asks for the whole takeoff ceiling while the car is still at standstill and
the lead is pulling away, and lets go once the car rolls. The CX-30 answers ~0.5 s late, so the car is
still stopped for most of the breakaway and gets it as a pulse just as it starts to move. Route 0000003e
7:37: target 0.67 -> 2.50 for 0.28 s at standstill (command 2.80 with GEN2's gas margin), back to 0.79;
the car felt 2.60 m/s^2 as it rolled and 1.09 0.75 s later. Routes 26-43 with Faster Lead Takeoff on
(11-26 to 12-04): 9 of 27 engaged launches behind a lead sent the ceiling while still stopped, and those
launches peaked at 2.1-2.9 m/s^2; the others peaked at a median 1.8, the driver's own (route 00000011) 1.9.

Upstream made the same call for the gas Highlander TSS2 (c70f8b4374): the confirmed departure floor still
releases the stop, and the planner's own target drives the launch.
"""
from opendbc.car.mazda.values import MazdaSafetyFlags


def gen2_takeoff(cp) -> bool:
  """Mazda GEN2 with openpilot longitudinal: the CX-30's launch rules apply."""
  return (getattr(cp, 'brand', '') == 'mazda' and bool(getattr(cp, 'openpilotLongitudinalControl', False)) and
          bool(int(getattr(cp, 'flags', 0)) & MazdaSafetyFlags.GEN2.value))
