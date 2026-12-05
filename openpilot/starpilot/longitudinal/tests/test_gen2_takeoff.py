from dataclasses import replace
from types import SimpleNamespace as NS
import pytest

from opendbc.car import gen_empty_fingerprint
from opendbc.car.mazda.interface import CarInterface
from opendbc.car.mazda.values import CAR, MazdaSafetyFlags
from openpilot.starpilot.longitudinal.enhanced_stop import StopPlan
from openpilot.starpilot.longitudinal.gen2_takeoff import gen2_takeoff
from openpilot.starpilot.longitudinal.lead_takeoff import LeadTakeoff, project
from openpilot.starpilot.longitudinal.tests.test_lead_takeoff import DRIVE, NOW, frame


def mazda_params(car):
  return CarInterface.get_params(car, gen_empty_fingerprint(), [], False, False, False)


def projected(cp):
  from openpilot.starpilot.longitudinal.tests.test_conditional_handoff import Frame as NativeFrame
  sm = NativeFrame()
  sm.recv_time = dict.fromkeys(sm, (NOW-5_000_000)/1e9)
  sm['carState'].vEgo, sm['carState'].standstill = 0., True
  return project(sm, cp, stop_plan=StopPlan(model_ns=NOW-5_000_000, takeoff_light_observed=True),
                 now_ns=NOW, drive_id=DRIVE, acceleration_max=3.5, mpc_accel=0., follow_seconds=1.45)


def test_gate_is_the_cx30_on_openpilot_long_only():
  cp = mazda_params(CAR.MAZDA_CX_30)
  assert cp.brand == 'mazda' and cp.openpilotLongitudinalControl and gen2_takeoff(cp)
  assert not gen2_takeoff(mazda_params(CAR.MAZDA_CX5))  # GEN1: stock cruise does the launch
  assert not gen2_takeoff(NS(brand='mazda', openpilotLongitudinalControl=False, flags=MazdaSafetyFlags.GEN2.value))
  assert not gen2_takeoff(NS(brand='toyota', openpilotLongitudinalControl=True, flags=MazdaSafetyFlags.GEN2.value))
  assert not gen2_takeoff(NS())


def test_cx30_projects_without_the_maximum_breakaway():
  cp = mazda_params(CAR.MAZDA_CX_30)
  observed = projected(cp)
  assert observed is not None and observed.eligible and observed.maximum_breakaway is False
  gen1 = projected(NS(brand='mazda', flags=MazdaSafetyFlags.GEN1.value, openpilotLongitudinalControl=True,
                      passive=False, dashcamOnly=False, notCar=False))
  assert gen1 is not None and gen1.maximum_breakaway is True


@pytest.mark.parametrize('cap', [1.2, 2., 3.5])
def test_cx30_departure_keeps_the_floor_and_never_sends_the_ceiling_at_standstill(cap):
  # Route 0000003e 7:32: lead 5 m ahead pulling away at 1 m/s, car still stopped, target .2
  selected = projected(mazda_params(CAR.MAZDA_CX_30)).maximum_breakaway
  lead = replace(frame().leads[0], distance=5., speed=1., acceleration=.5)
  policy = LeadTakeoff()
  for tick in range(20):
    result = policy.step(True, frame(tick, leads=(lead,), acceleration_max=cap, maximum_breakaway=selected), .2, False)
    assert result == (.35 if tick >= 7 else .25, False)  # the floor still releases the stop; no pulse to cap
  # The planner's own target still drives the launch
  assert LeadTakeoff().step(True, frame(leads=(lead,), acceleration_max=cap, maximum_breakaway=selected),
                            .8, False) == (.8, False)
  # A stopped plan is still released once the departure is confirmed (0.35 s), at the floor
  policy = LeadTakeoff()
  for tick in range(7):
    assert policy.step(True, frame(tick, leads=(lead,), acceleration_max=cap, maximum_breakaway=selected),
                       0., True) == (0., True)
  assert policy.step(True, frame(7, leads=(lead,), acceleration_max=cap, maximum_breakaway=selected),
                     0., True) == (.35, False)
