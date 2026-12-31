import os
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.hyundai.ecu_startup import Outcome
from opendbc.car.hyundai.interface import CarInterface
from opendbc.car.hyundai.radar_interface import RadarInterface
from opendbc.car.hyundai.tests.test_carnival_long_aol import local_frame, local_fw, local_traffic, power_frames, sorento_layout, source_frames
from opendbc.car.hyundai.tests.test_ccnc_six import params
from opendbc.car.hyundai.tests.test_niro_hda2_alpha_bsm import niro_interface
from opendbc.car.hyundai.tests.test_torque_ev_startup import Keeper
from opendbc.car.hyundai.values import CAR
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.car.card import Car
from openpilot.starpilot.car.hyundai import carnival_startup, carnival_stock_hold
from openpilot.starpilot.vehicle_startup import VehicleStartupOwner

Gear = structs.CarState.GearShifter
PLATFORMS = ((CAR.KIA_SORENTO_2024, True), (CAR.KIA_CARNIVAL_2025, True), (CAR.KIA_CARNIVAL_2025, False),
             (CAR.KIA_CARNIVAL_HEV_4TH_GEN, True), (CAR.KIA_CARNIVAL_HEV_4TH_GEN, False))


def car_params(platform, exact):
  if platform == CAR.KIA_NIRO_EV_2ND_GEN:
    return niro_interface(True, b"\xf1\x00SG2 ADRV 1.00 1.05 220609").CP
  if platform == CAR.KIA_CARNIVAL_2025:
    cp = params(platform, hda2=True, alt_buttons=True, alpha=True, adas=True, alt_lka=True)
    cp.deprecated.enableBsm = exact
  elif platform == CAR.KIA_SORENTO_2024:
    fp, fw = sorento_layout()
    cp = CarInterface.get_params(platform, fp, fw, True, False, False)
  else:
    fp = gen_empty_fingerprint()
    fp[1].update({0x1AA: 16, 0x130: 32, 0x105: 32, 0x175: 24, 0xA0: 24, 0xEA: 24, 0x1A0: 32, 0xFA: 8})
    fp[2].update({0x110: 32, 0x362: 32})
    cp = CarInterface.get_params(platform, fp, [structs.CarParams.CarFw(ecu="adas", address=0x730, bus=1)], True, False, False)
  if exact:
    cp.carFw = local_fw(platform)
  return cp


class Drive:
  def __init__(self, platform, exact, now, reply):
    self.now, self.platform, self.tick = now, platform, 0
    self.requests = []
    self.accepted = reply[0] == 0x68
    self.saved = Params()
    for key in ("OpenpilotEnabledToggle", "AlphaLongitudinalEnabled", "AlwaysOnLateral"):
      self.saved.put_bool(key, True, block=True)
    self.cp = car_params(platform, exact)
    self.fresh = car_params(platform, exact)
    self.holder = VehicleStartupOwner()
    prepared = self.holder.prepare(self.cp, CarInterface, (list, lambda frames: None), requested=True,
                                   admission=lambda: True, defer_until_controls=True)
    self.startup = self.holder.owner
    self.startup.clock, self.startup.keeper_factory = lambda: now[0] / 1e9, Keeper

    def query(sender, receiver, bus, addresses, commands, responses):
      class Query:
        def get_data(_, timeout):
          sender([(0x730, bytes([len(commands[0])]) + commands[0] + bytes(7 - len(commands[0])), bus)])
          self.requests.append(commands[0])
          if commands[0] == b"\x10\x03":
            return {(0x730, None): b"\x00\x32\x01\xf4"}
          restoring = commands[0] == b"\x28\x00\x01" and self.accepted
          return {(0x730, None): reply if commands[0][:1] == b"\x28" and not restoring else b""}
      return Query()

    self.startup._query = query
    self.card = Car(CI=CarInterface(prepared), RI=RadarInterface(prepared), startup_owner=self.startup)
    self.startup.admission = self.card.startup_diagnostic_admission
    self.card.params.put_bool("IsOffroad", False, block=True)

  def step(self, gear, *, standstill=True, controls=False, can_valid=True, engaged=False, fault=False, power=3, seconds=.01):
    for _ in range(round(seconds * 100)):
      self.now[0] += 10_000_000
      self.tick += 1
      frames = source_frames(self.card.CI, self.tick, parked=True)
      frames = [f for f in frames if f[0] not in (0x1A0, 0x1BA)] + [local_frame(0x1A0, self.tick, 1), local_frame(0x1BA, self.tick, 1)]
      frames = frames + local_traffic(self.tick) + power_frames(self.tick, power)
      if self.accepted and self.startup.outcome is Outcome.PENDING and self.startup.disable_attempted:
        local = self.startup.carnival_can
        quiet = local.muted if local.full_mute else local.replaced
        frames = [f for f in frames if not (f[2] == 1 and f[0] in quiet) and not (local.full_mute and f[0] in local.streams)]
      packets = [(self.now[0], frames)]
      self.card.CI.update(packets)
      state = structs.CarState(gearShifter=gear, standstill=standstill, canValid=can_valid, accFaulted=fault,
                               cruiseState=structs.CarState.CruiseState(available=True, enabled=engaged))
      self.card.CI.CS.out = state
      self.card._deferred_radar_can = packets
      update = type(self.startup.stock_monitor).update if self.startup.stock_monitor is not None else None
      control = messaging.new_message("carControl", valid=True, logMonoTime=self.now[0])
      panda = messaging.new_message("pandaStates", 1, valid=True, logMonoTime=self.now[0])
      panda.pandaStates[0].safetyModel, panda.pandaStates[0].safetyParam = "elm327", 1
      panda.pandaStates[0].ignitionLine = True
      self.card.sm.update_msgs(self.now[0] / 1e9, [control.as_reader(), panda.as_reader()])

      def monitor(interface, can_list, state=state, update=update):
        update(interface, can_list)
        return state

      with patch.object(self.card, "state_update", return_value=(state, None)), patch.object(self.card, "state_publish"), \
           patch.object(self.card, "radar_publish"), patch.object(self.card, "radar_update"):
        if update is None:
          self.card._step()
        else:
          with patch.object(type(self.startup.stock_monitor), "update", monitor):
            self.card._step()
      if controls:
        self.card.controls_update(state, self.card.sm["carControl"])

  @property
  def restarting(self):
    return self.saved.get_bool("OnroadCycleRequested")

  def next_start(self):
    with patch("openpilot.common.swaglog.cloudlog.event") as event:
      return (*carnival_startup(self.fresh, True, lambda wait: []), event)


@contextmanager
def drive(platform, exact=True, reply=b"\x7f\x28\x22"):
  now = [100_000_000_000]
  with OpenpilotPrefix(), patch.dict(os.environ, {"SIMULATION": "0", "AOL_REPLAY_RUNTIME": "1"}), \
       patch("time.clock_gettime_ns", side_effect=lambda clock: now[0]), \
       patch("time.monotonic_ns", side_effect=lambda: now[0]), \
       patch("time.monotonic", side_effect=lambda: now[0] / 1e9), \
       patch("time.sleep", side_effect=lambda seconds: now.__setitem__(0, now[0] + round(seconds * 1e9))):
    d = Drive(platform, exact, now, reply)
    try:
      yield d
    finally:
      carnival_stock_hold().unlink(missing_ok=True)
      d.holder.close()


@pytest.mark.parametrize("platform,exact", PLATFORMS)
@pytest.mark.parametrize("gear", (Gear.reverse, Gear.neutral, Gear.drive))
def test_leaving_park_before_the_request_restarts_on_factory_cruise(platform, exact, gear):
  with drive(platform, exact) as d:
    d.step(Gear.park, seconds=1)
    assert not d.restarting
    d.step(gear, seconds=2)
    assert d.restarting and not d.requests and not d.card.ci_initialized
    assert d.saved.get_bool("AlphaLongitudinalEnabled")
    selected, requested, event = d.next_start()
    assert not requested and selected.pcmCruise and not selected.openpilotLongitudinalControl
    assert event.call_args.kwargs["reason"] == "left_park"


@pytest.mark.parametrize("platform,exact", PLATFORMS)
def test_restart_waits_for_the_next_stop(platform, exact):
  with drive(platform, exact) as d:
    d.step(Gear.park, seconds=1)
    d.step(Gear.drive, seconds=.1)
    d.step(Gear.drive, standstill=False, controls=True, seconds=20)
    assert not d.restarting and not d.requests
    d.step(Gear.drive, controls=True, engaged=True, seconds=2)
    d.step(Gear.drive, controls=True, fault=True, seconds=2)
    assert not d.restarting
    d.step(Gear.drive, controls=True, seconds=.5)
    assert d.restarting and not d.requests


@pytest.mark.parametrize("platform,exact", PLATFORMS)
def test_returning_to_park_never_sends_a_late_request(platform, exact):
  with drive(platform, exact) as d:
    d.step(Gear.park, seconds=1)
    d.step(Gear.drive, standstill=False, seconds=5)
    d.step(Gear.park, controls=True, seconds=2)
    assert d.restarting and not d.requests


@pytest.mark.parametrize("platform,exact", PLATFORMS)
def test_unsettled_gear_does_not_fall_back(platform, exact):
  with drive(platform, exact) as d:
    d.step(Gear.unknown, seconds=2)
    d.step(Gear.drive, can_valid=False, seconds=2)
    for _ in range(5):
      d.step(Gear.drive, seconds=.2)
      d.step(Gear.unknown, seconds=.05)
      d.step(Gear.park, seconds=.2)
    assert not d.restarting and d.startup.outcome is Outcome.PENDING and not d.requests


@pytest.mark.parametrize("platform,exact", PLATFORMS)
def test_leaving_park_after_a_refusal_restarts_at_a_stop(platform, exact):
  with drive(platform, exact) as d:
    d.step(Gear.park, seconds=1)
    d.step(Gear.park, controls=True)
    assert d.requests and d.startup.outcome is Outcome.STOCK_RESTART_PENDING
    sent = len(d.requests)
    d.step(Gear.drive, controls=True, seconds=1)
    d.step(Gear.drive, standstill=False, controls=True, seconds=10)
    assert not d.restarting
    d.step(Gear.drive, controls=True, seconds=1)
    assert d.restarting and len(d.requests) == sent


@pytest.mark.parametrize("platform", (CAR.KIA_SORENTO_2024, CAR.KIA_CARNIVAL_2025, CAR.KIA_CARNIVAL_HEV_4TH_GEN))
def test_leaving_park_after_an_accepted_request_waits_out_the_diagnostic_session(platform):
  with drive(platform, reply=b"\x68\x01" if platform == CAR.KIA_SORENTO_2024 else b"\x68\x03") as d:
    d.step(Gear.park, seconds=1)
    d.step(Gear.park, controls=True)
    assert d.startup.outcome is Outcome.PENDING and d.startup.disable_attempted
    d.step(Gear.park, controls=True, seconds=.1)
    assert d.startup.outcome is Outcome.PENDING
    d.step(Gear.drive)
    assert d.startup.outcome is Outcome.STOCK_RESTART_PENDING and d.startup.restored
    assert not d.startup.carnival_failure["conflict"] and not d.startup.carnival_failure["parked"]
    d.step(Gear.drive, controls=True, seconds=5)
    assert not d.restarting
    d.step(Gear.drive, controls=True, seconds=1)
    assert d.restarting


def test_other_deferred_cars_are_unchanged():
  with drive(CAR.KIA_NIRO_EV_2ND_GEN) as d:
    d.step(Gear.park, seconds=1)
    d.step(Gear.drive, seconds=10)
    assert not d.restarting and d.startup.outcome is Outcome.PENDING and d.startup.stock_monitor is None


@pytest.mark.parametrize("platform", (CAR.KIA_SORENTO_2024, CAR.KIA_CARNIVAL_2025, CAR.KIA_CARNIVAL_HEV_4TH_GEN))
def test_alpha_long_off_never_starts_a_takeover(platform):
  cp = car_params(platform, True)
  receive = []
  assert carnival_startup(cp, False, lambda wait: receive.append(wait)) == (cp, False) and not receive
  if platform == CAR.KIA_SORENTO_2024:
    fp, fw = sorento_layout()
    stock = CarInterface.get_params(platform, fp, fw, False, False, False)
    assert stock.pcmCruise and not stock.openpilotLongitudinalControl and not stock.dashcamOnly
    assert CarInterface.startup_owner(stock, (list, lambda frames: None), requested=False) is None
