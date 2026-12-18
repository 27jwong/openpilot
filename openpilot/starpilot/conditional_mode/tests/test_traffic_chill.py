import unittest
from types import SimpleNamespace

from openpilot.starpilot.conditional_mode.traffic_chill import traffic_chill_active

DRIVE = 5_000_000_000


def sm_with(*, effective=True, accepted=True, drive=DRIVE, seen=True, alive=True, valid=True):
  traffic = SimpleNamespace(effective=effective, accepted=accepted, driveStartMonoTime=drive)
  return {'slcState': SimpleNamespace(trafficMode=traffic)}, {'seen': {'slcState': seen}, 'alive': {'slcState': alive},
                                                              'valid': {'slcState': valid}}


class Sm(dict):
  def __init__(self, **kw):
    state, flags = sm_with(**kw)
    super().__init__(state)
    self.seen, self.alive, self.valid = flags['seen'], flags['alive'], flags['valid']


class TestTrafficChill(unittest.TestCase):
  def test_active_when_traffic_is_effective_this_drive(self):
    self.assertTrue(traffic_chill_active(Sm(), DRIVE))

  def test_off_when_not_effective_or_not_accepted(self):
    self.assertFalse(traffic_chill_active(Sm(effective=False), DRIVE))
    self.assertFalse(traffic_chill_active(Sm(accepted=False), DRIVE))

  def test_off_for_another_drive_or_no_drive(self):
    self.assertFalse(traffic_chill_active(Sm(drive=DRIVE - 1), DRIVE))
    self.assertFalse(traffic_chill_active(Sm(), 0))

  def test_off_when_the_status_is_missing_or_stale(self):
    for kw in ({'seen': False}, {'alive': False}, {'valid': False}):
      self.assertFalse(traffic_chill_active(Sm(**kw), DRIVE), kw)


if __name__ == '__main__':
  unittest.main()
