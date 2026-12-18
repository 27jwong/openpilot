"""Traffic Mode drives in Chill.

Upstream removed Conditional Experimental Mode, so the car now requests End to End on every drive. Traffic Mode's
follow time and jerk values only shape the ACC planner, so in End to End the model sets the gap and the lead drifts
away (people cut in). While the planner reports Traffic Mode effective, selfdrived drops the experimental request;
the driver's own choice returns the moment Traffic Mode is turned off. Nothing is saved, and a missing, stale or
other-drive status leaves the request alone.
"""


def traffic_chill_active(sm, drive_id: int) -> bool:
  if drive_id <= 0 or not (sm.seen['slcState'] and sm.alive['slcState'] and sm.valid['slcState']):
    return False
  traffic = sm['slcState'].trafficMode
  return bool(traffic.effective and traffic.accepted and int(traffic.driveStartMonoTime) == drive_id)
