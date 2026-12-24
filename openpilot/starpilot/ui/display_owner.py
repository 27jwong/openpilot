"""Parked, source-bound editor for the opt-in native display preferences."""

from collections.abc import Callable
from dataclasses import replace
import math

from openpilot.starpilot.ui.display_preferences import (
  AMOUNTS, AUTO, GPU_LOADING, BRIGHTNESS, CUSTOM_KEYS, DISPLAY_SWITCHES, KEYS, MASTER, RETAIN_CAMERA_SATURATION,
  SCREEN_OFF, SCREEN_OFF_DESCRIPTION, SCREEN_OFF_MINUTES, WAKE_ACTIONS, WAKE_ALERTS, WAKE_CONFIDENCE, WAKE_CONFIDENCE_ACTION,
  WAKE_DRIVE_END, WAKE_DRIVE_START, WAKE_ENGAGEMENT, WAKE_KEYS, WAKE_PEDALS, WAKE_SPEED, WAKE_SPEED_ACTION, WAKE_STEERING,
  WAKE_THRESHOLDS, WAKE_TURN_SIGNAL, default_value, read_choice,
)
from openpilot.starpilot.ui.feature_settings_state import SCREEN_ACTIONS, FeatureRow, FeatureSettingsRequest, FeatureSettingsState
from openpilot.starpilot.ui.presentation import Profile


LABELS = {
  MASTER: "Custom Display Settings",
  "ScreenBrightness": "Parked Brightness",
  "ScreenBrightnessOnroad": "Driving Brightness",
  "ScreenTimeout": "Parked Screen Timeout",
  "ScreenTimeoutOnroad": "Driving Interaction Timeout",
  SCREEN_OFF: "Turn Off Comma Screen",
  SCREEN_OFF_MINUTES: "On-Road Screen Off Timer",
  WAKE_DRIVE_START: "Drive Starts",
  WAKE_DRIVE_END: "Drive Ends",
  WAKE_ENGAGEMENT: "Engagement Changes",
  WAKE_ALERTS: "New Alerts",
  WAKE_STEERING: "Steering Override",
  WAKE_PEDALS: "Pedal Override",
  WAKE_TURN_SIGNAL: "Turn Signal",
  WAKE_CONFIDENCE_ACTION: "Low Model Confidence",
  WAKE_CONFIDENCE: "Model Confidence Below",
  WAKE_SPEED_ACTION: "Low Speed",
  WAKE_SPEED: "Speed Below",
  GPU_LOADING: "Keep Screen On While eGPU Loads",
  RETAIN_CAMERA_SATURATION: "Retain color saturation through all engagement levels",
}
WAKE_REASONS = {
  WAKE_DRIVE_START: "When you start the car.",
  WAKE_DRIVE_END: "When you turn the car off.",
  WAKE_ENGAGEMENT: "When openpilot or Always On Lateral engages or disengages.",
  WAKE_ALERTS: "When an alert appears or changes. Red alerts always turn the screen on.",
  WAKE_STEERING: "When you steer while openpilot is steering.",
  WAKE_PEDALS: "Gas or brake while openpilot or cruise controls speed.",
  WAKE_TURN_SIGNAL: "While a turn signal is on.",
  WAKE_CONFIDENCE_ACTION: "While the confidence ball is below the level you choose.",
  WAKE_CONFIDENCE: "The ball is yellow under 50% and red under 20%.",
  WAKE_SPEED_ACTION: "While you drive slower than the speed you choose.",
  WAKE_SPEED: "Uses the speed on your dash.",
}
WAKE_TITLE = "Screen On/Off Conditions"
WAKE_SUBTITLE = "What turns the driving screen on or off. A tap or a red alert always turns it on."
WAKE_PAGE = "display:wake"
AUTO_PREFIX = "display:auto:"
ACTION_CHOICES = (SCREEN_ACTIONS[2], SCREEN_ACTIONS[0], SCREEN_ACTIONS[1])  # off, no effect, on
INDEPENDENT = (SCREEN_OFF, SCREEN_OFF_MINUTES, *WAKE_KEYS, GPU_LOADING, RETAIN_CAMERA_SATURATION)
BRIGHTNESS_CHOICES = ("Auto",) + tuple(f"{number}%" for number in range(5, 101))
TIMEOUT_CHOICES = tuple(f"{number} s" for number in range(5, 61, 5))


def _display(key: str, value: int | None, valid: bool, unsupported: bool) -> str:
  if unsupported:
    return "Saved Off (unsupported)"
  if not valid or value is None:
    return "Invalid saved choice"
  if key in DISPLAY_SWITCHES:
    return "On" if value else "Off"
  if key in WAKE_ACTIONS:
    return SCREEN_ACTIONS[value]
  if key in BRIGHTNESS:
    return "Auto" if value == AUTO else str(value)
  return str(value)


def wake_rows(rows: tuple[FeatureRow, ...]) -> tuple[FeatureRow, ...]:
  """The conditions, without the threshold of one that has no effect."""
  idle = {row.key for row in rows if row.value == SCREEN_ACTIONS[0]}
  return tuple(row for row in rows if row.key in WAKE_KEYS and WAKE_THRESHOLDS.get(row.key) not in idle)


def nest_wake_rows(rows: tuple[FeatureRow, ...]) -> tuple[FeatureRow, ...]:
  """For the large display page: one row that opens the conditions, in place of all of them."""
  used = sum(row.key in WAKE_ACTIONS and row.value in SCREEN_ACTIONS[1:] for row in rows)
  sleeps = any(row.key == SCREEN_OFF and row.value == "On" for row in rows)
  entry = FeatureRow("", WAKE_TITLE, f"{used} in use" if used else "None in use", page=WAKE_PAGE, available=True,
                     reason="What turns the driving screen on or off." if sleeps else "Requires Turn Off Comma Screen.")
  return tuple(entry if row.key == WAKE_KEYS[0] else row for row in rows if row.key not in WAKE_KEYS[1:])


class DisplayOwner:
  def __init__(self, params, parked: Callable[[], bool], *, gpu_capable=None):
    from openpilot.common.hardware import HARDWARE
    self.gpu_capable = HARDWARE.get_device_type() in ("tici", "mici") if gpu_capable is None else bool(gpu_capable)
    self.params = params
    self.parked = parked

  def snapshot(self, profile: Profile) -> FeatureSettingsState:
    large = profile == Profile.LARGE
    parked = self.parked()
    saved = {key: read_choice(self.params, key, large=large) for key in KEYS}
    master = saved[MASTER]
    units = {**dict.fromkeys((*BRIGHTNESS, WAKE_CONFIDENCE), "%"), SCREEN_OFF_MINUTES: "min",
             WAKE_SPEED: "km/h" if self.params.get_bool("IsMetric") else "mph"}
    rows = []
    for key in KEYS:
      if key == GPU_LOADING and not self.gpu_capable:
        continue
      choice = saved[key]
      valid = choice.valid
      value = _display(key, choice.value, valid, choice.unsupported)
      if not choice.readable:
        reason = "Saved choice cannot be read"
      elif choice.unsupported:
        reason = "Choose Auto before enabling custom display"
      elif not valid:
        reason = "Choose default to repair"
      elif key in (SCREEN_OFF, GPU_LOADING):
        reason = (SCREEN_OFF_DESCRIPTION if key == SCREEN_OFF else
                  "Keep the driving screen awake while an eGPU model loads. Manual Screen Off still takes priority.")
      elif key == SCREEN_OFF_MINUTES:
        reason = "Requires Turn Off Comma Screen. 0 min uses the existing Driving Interaction Timeout."
      elif key in WAKE_REASONS:
        reason = WAKE_REASONS[key] if saved[SCREEN_OFF].value == 1 else "Requires Turn Off Comma Screen."
      elif key == RETAIN_CAMERA_SATURATION:
        reason = "Keeps the road camera at full color even when disengaged."
      elif key != MASTER and master.value != 1:
        reason = "Saved; custom display is off"
      elif key == "ScreenTimeoutOnroad":
        reason = "Returns to driving view; also turns off the screen if no separate screen-off timer is set"
      else:
        reason = ""
      boolean = key in DISPLAY_SWITCHES
      three_way = key in WAKE_ACTIONS
      repair = "Off" if boolean else SCREEN_ACTIONS[default_value(key, large=large)] if three_way else "0 min" if key == SCREEN_OFF_MINUTES else \
        str(default_value(key, large=large)) if key in AMOUNTS else "Auto" if key in BRIGHTNESS else \
        "30 s" if key == "ScreenTimeout" else "10 s" if large else "5 s"
      dependencies = (() if key in INDEPENDENT else tuple((name, saved[name].raw) for name in CUSTOM_KEYS) if key == MASTER else
                      ((MASTER, master.raw),))
      editable = parked and choice.readable and (boolean or key in INDEPENDENT or master.valid and master.value == 1 or not valid)
      switch = boolean or three_way
      numeric = valid and not switch and choice.value != AUTO
      rows.append(FeatureRow(key, LABELS[key], value, source=choice.raw,
                             choices=("Off", "On") if boolean else ACTION_CHOICES if three_way else
                                     (("Auto",) if numeric else BRIGHTNESS_CHOICES) if key in BRIGHTNESS else (),
                             step=(AMOUNTS[key][0] if key in AMOUNTS else 1.0 if key in BRIGHTNESS else 5.0) if valid and not switch else 0.0,
                             minimum=AMOUNTS[key][1] if key in AMOUNTS else 5.0,
                             maximum=AMOUNTS[key][2] if key in AMOUNTS else 100.0 if key in BRIGHTNESS else 60.0,
                             unit=units.get(key, "s") if valid and not switch else "",
                             available=editable, reason=reason,
                             repair_value=repair if not valid and choice.readable else "",
                             dependencies=dependencies))
      if key in BRIGHTNESS and valid and choice.value != AUTO:
        rows.append(FeatureRow(AUTO_PREFIX + key, "Use Auto " + LABELS[key], "Fixed level saved",
                               source=choice.raw, available=editable,
                               repair_value="Auto", dependencies=((MASTER, master.raw),)))
    defaults = {key: ('Off' if key in DISPLAY_SWITCHES else 'Auto' if key in BRIGHTNESS else str(default_value(key, large=large)))
                for key in KEYS}
    defaults |= {key: SCREEN_ACTIONS[default_value(key, large=large)] for key in WAKE_ACTIONS}
    if saved[SCREEN_OFF_MINUTES].value:  # Until chosen, these two restart the timer.
      defaults |= dict.fromkeys((WAKE_ENGAGEMENT, WAKE_ALERTS), SCREEN_ACTIONS[1])
    rows = tuple(replace(row, default_value=defaults[row.key]) if row.key in defaults else row for row in rows)
    return FeatureSettingsState(page="display", title="Display", subtitle="Saved brightness and interaction timing.",
                                rows=tuple(rows), parked=parked)

  def apply(self, request: FeatureSettingsRequest) -> bool:
    key = request.key.removeprefix(AUTO_PREFIX)
    if key not in KEYS or not self.parked() or key == GPU_LOADING and not self.gpu_capable:
      return False
    if request.key.startswith(AUTO_PREFIX) and key not in BRIGHTNESS:
      return False
    if key in DISPLAY_SWITCHES:
      if request.value not in ("Off", "On"):
        return False
      desired = int(request.value == "On")
    elif key in WAKE_ACTIONS:
      if request.value not in SCREEN_ACTIONS:
        return False
      desired = SCREEN_ACTIONS.index(request.value)
    elif key in BRIGHTNESS:
      if request.value == "Auto":
        desired = AUTO
      else:
        try:
          number = float(request.value.removesuffix("%"))
        except ValueError:
          return False
        if not math.isfinite(number) or not number.is_integer() or not 5 <= number <= 100:
          return False
        desired = int(number)
    elif key in AMOUNTS:
      try:
        number = float(request.value.removesuffix(" min"))
      except ValueError:
        return False
      step, minimum, maximum = AMOUNTS[key]
      if not number.is_integer() or number % step or not minimum <= number <= maximum:
        return False
      desired = int(number)
    else:
      try:
        number = float(request.value.removesuffix(" s"))
      except ValueError:
        return False
      if not math.isfinite(number) or not number.is_integer() or int(number) % 5 or not 5 <= number <= 60:
        return False
      desired = int(number)
    for final in (False, True):
      if not self.parked():
        return False
      observed = read_choice(self.params, key, large=True)
      if not observed.readable or observed.raw != request.expected:
        return False
      # Turning the master off stays available even when other saved choices
      # are corrupt or have changed while the user was viewing the page.
      if key not in INDEPENDENT and not (key == MASTER and desired == 0):
        expected = dict(request.dependencies)
        required = set(CUSTOM_KEYS) if key == MASTER else {MASTER}
        if set(expected) != required:
          return False
        for name in required:
          source = read_choice(self.params, name, large=True)
          if not source.readable or source.raw != expected[name] or (key == MASTER and not source.valid):
            return False
          if key != MASTER and observed.valid and (not source.valid or source.value != 1):
            return False
      if not final:
        continue
    try:
      if key in DISPLAY_SWITCHES:
        self.params.put_bool(key, bool(desired), block=True)
      else:
        self.params.put(key, desired, block=True)
    except (OSError, KeyError, TypeError, ValueError):
      return False
    result = read_choice(self.params, key, large=True)
    return result.readable and result.valid and result.value == desired
