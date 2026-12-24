"""Strict saved display choices; absent/invalid values preserve native policy."""

from dataclasses import dataclass
import os
import stat
from typing import Any


MASTER = "StarPilotDisplayPreferencesEnabled"
BRIGHTNESS = ("ScreenBrightness", "ScreenBrightnessOnroad")
TIMEOUTS = ("ScreenTimeout", "ScreenTimeoutOnroad")
GPU_LOADING = "KeepScreenOnGpuLoading"
SCREEN_OFF = "TurnOffCommaScreen"
SCREEN_OFF_MINUTES = "OnroadScreenOffMinutes"
RETAIN_CAMERA_SATURATION = "RetainCameraSaturation"
WAKE_STEERING = "ScreenWakeSteering"
WAKE_PEDALS = "ScreenWakePedals"
WAKE_TURN_SIGNAL = "ScreenWakeTurnSignal"
WAKE_CONFIDENCE_ACTION = "ScreenWakeConfidenceAction"
WAKE_CONFIDENCE = "ScreenWakeConfidence"
WAKE_SPEED_ACTION = "ScreenWakeSpeedAction"
WAKE_SPEED = "ScreenWakeSpeed"  # in the driver's own speed unit
WAKE_DRIVE_START = "ScreenWakeDriveStart"
WAKE_DRIVE_END = "ScreenWakeDriveEnd"
WAKE_ENGAGEMENT = "ScreenWakeEngagement"
WAKE_ALERTS = "ScreenWakeAlerts"
WAKE_THRESHOLDS = {WAKE_CONFIDENCE: WAKE_CONFIDENCE_ACTION, WAKE_SPEED: WAKE_SPEED_ACTION}
WAKE_KEYS = (WAKE_DRIVE_START, WAKE_DRIVE_END, WAKE_ENGAGEMENT, WAKE_ALERTS, WAKE_STEERING, WAKE_PEDALS, WAKE_TURN_SIGNAL,
             WAKE_CONFIDENCE_ACTION, WAKE_CONFIDENCE, WAKE_SPEED_ACTION, WAKE_SPEED)
WAKE_ACTIONS = tuple(key for key in WAKE_KEYS if key not in WAKE_THRESHOLDS)
NO_EFFECT, TURN_ON, TURN_OFF = 0, 1, 2  # as saved: these began as switches, where 1 was On
AMOUNTS = {SCREEN_OFF_MINUTES: (1, 0, 30), WAKE_CONFIDENCE: (5, 5, 95), WAKE_SPEED: (5, 5, 120)}  # step, minimum, maximum
CUSTOM_KEYS = (*BRIGHTNESS, *TIMEOUTS)
DISPLAY_SWITCHES = (MASTER, SCREEN_OFF, GPU_LOADING, RETAIN_CAMERA_SATURATION)
KEYS = (MASTER, *CUSTOM_KEYS, SCREEN_OFF, SCREEN_OFF_MINUTES, *WAKE_KEYS, GPU_LOADING, RETAIN_CAMERA_SATURATION)
SCREEN_OFF_DESCRIPTION = "Pauses Comma UI rendering to save CPU/GPU. Tap once to wake."
MAX_RAW_BYTES = 16
AUTO = 101


@dataclass(frozen=True)
class SavedChoice:
  raw: bytes | None
  value: int | None
  readable: bool = True
  unsupported: bool = False

  @property
  def valid(self) -> bool:
    return self.readable and self.value is not None and not self.unsupported


def default_value(key: str, *, large: bool) -> int:
  if key in (WAKE_DRIVE_START, WAKE_DRIVE_END):
    return TURN_ON
  if key in WAKE_THRESHOLDS:
    return 20 if key == WAKE_CONFIDENCE else 5
  if key in DISPLAY_SWITCHES or key in AMOUNTS or key in WAKE_ACTIONS:
    return 0
  if key in BRIGHTNESS:
    return AUTO
  if key == "ScreenTimeout":
    return 30
  if key == "ScreenTimeoutOnroad":
    return 10 if large else 5
  raise KeyError(key)


def unset_value(params: Any, key: str, *, large: bool) -> int:
  """What a setting does until the driver chooses, where that depends on another one."""
  if key in (WAKE_ENGAGEMENT, WAKE_ALERTS):  # They restart the On-Road Screen Off Timer.
    return TURN_ON if read_choice(params, SCREEN_OFF_MINUTES, large=large).value else NO_EFFECT
  for threshold, action in WAKE_THRESHOLDS.items():
    if key == action:  # Before there was a choice, a saved threshold turned the screen on and 0 was off.
      saved = read_choice(params, threshold, large=large)
      return TURN_ON if saved.valid and saved.raw not in (None, b"0") else NO_EFFECT
  return default_value(key, large=large)


def read_choice(params: Any, key: str, *, large: bool) -> SavedChoice:
  if key not in KEYS:
    raise KeyError(key)
  try:
    descriptor = os.open(params.get_param_path(key), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
  except FileNotFoundError:
    return SavedChoice(None, unset_value(params, key, large=large))
  except (AttributeError, OSError, TypeError, ValueError):
    return SavedChoice(None, None, False)
  try:
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
      return SavedChoice(None, None, False)
    raw = os.read(descriptor, MAX_RAW_BYTES + 1)
  except OSError:
    return SavedChoice(None, None, False)
  finally:
    os.close(descriptor)
  if len(raw) > MAX_RAW_BYTES:
    return SavedChoice(raw, None, False)
  if not raw or not raw.isascii() or not raw.isdigit() or (len(raw) > 1 and raw[0] == ord("0")):
    return SavedChoice(raw, None)
  value = int(raw)
  if key in DISPLAY_SWITCHES:
    return SavedChoice(raw, value if value in (0, 1) else None)
  if key in WAKE_ACTIONS:
    return SavedChoice(raw, value if value in (NO_EFFECT, TURN_ON, TURN_OFF) else None)
  if key in WAKE_THRESHOLDS and value == 0:
    return SavedChoice(raw, default_value(key, large=large))
  if key in AMOUNTS:
    step, minimum, maximum = AMOUNTS[key]
    return SavedChoice(raw, value if minimum <= value <= maximum and value % step == 0 else None)
  if key in BRIGHTNESS:
    return SavedChoice(raw, value if 5 <= value <= 100 or value in (0, AUTO) else None,
                       unsupported=value == 0)
  return SavedChoice(raw, value if 5 <= value <= 60 and value % 5 == 0 else None)


@dataclass(frozen=True)
class DisplayPreferences:
  keep_screen_on_gpu_loading: bool = False
  enabled: bool = False
  turn_off_screen: bool = False
  parked_brightness: int = AUTO
  driving_brightness: int = AUTO
  parked_timeout: int = 30
  driving_timeout: int = 10
  screen_off_minutes: int = 0
  retain_camera_saturation: bool = False
  # NO_EFFECT, TURN_ON or TURN_OFF
  wake_drive_start: int = TURN_ON
  wake_drive_end: int = TURN_ON
  wake_engagement: int = NO_EFFECT
  wake_alerts: int = NO_EFFECT
  wake_steering: int = NO_EFFECT
  wake_pedals: int = NO_EFFECT
  wake_turn_signal: int = NO_EFFECT
  wake_confidence_action: int = NO_EFFECT
  wake_speed_action: int = NO_EFFECT
  # Their thresholds
  wake_confidence: int = 20
  wake_speed: int = 5

  @property
  def wakes(self) -> bool:
    """Whether anything during a drive changes the screen."""
    return bool(self.wake_engagement or self.wake_alerts or self.wake_steering or self.wake_pedals or self.wake_turn_signal or
                self.wake_confidence_action or self.wake_speed_action)


def read_preferences(params: Any, *, large: bool) -> DisplayPreferences:
  gpu = read_choice(params, GPU_LOADING, large=large)
  keep_gpu = gpu.valid and gpu.value == 1
  master = read_choice(params, MASTER, large=large)
  screen_off = read_choice(params, SCREEN_OFF, large=large)
  turn_off_screen = screen_off.valid and screen_off.value == 1
  minutes = read_choice(params, SCREEN_OFF_MINUTES, large=large)
  screen_off_minutes = (minutes.value or 0) if minutes.valid else 0
  saturation = read_choice(params, RETAIN_CAMERA_SATURATION, large=large)
  retain_camera_saturation = saturation.valid and saturation.value == 1
  def chosen(key: str, unset: int = 0) -> int:
    choice = read_choice(params, key, large=large)
    return choice.value if choice.valid and choice.value is not None else unset
  wake: dict[str, Any] = {
    "wake_drive_start": chosen(WAKE_DRIVE_START, TURN_ON),
    "wake_drive_end": chosen(WAKE_DRIVE_END, TURN_ON),
    "wake_engagement": chosen(WAKE_ENGAGEMENT),
    "wake_alerts": chosen(WAKE_ALERTS),
    "wake_steering": chosen(WAKE_STEERING),
    "wake_pedals": chosen(WAKE_PEDALS),
    "wake_turn_signal": chosen(WAKE_TURN_SIGNAL),
    "wake_confidence_action": chosen(WAKE_CONFIDENCE_ACTION),
    "wake_speed_action": chosen(WAKE_SPEED_ACTION),
    "wake_confidence": chosen(WAKE_CONFIDENCE),
    "wake_speed": chosen(WAKE_SPEED),
  }
  if not master.valid or master.value != 1:
    return DisplayPreferences(keep_screen_on_gpu_loading=keep_gpu, turn_off_screen=turn_off_screen,
                              driving_timeout=default_value("ScreenTimeoutOnroad", large=large),
                              screen_off_minutes=screen_off_minutes, retain_camera_saturation=retain_camera_saturation, **wake)
  values = {key: read_choice(params, key, large=large) for key in CUSTOM_KEYS}
  def effective(key: str) -> int:
    saved = values[key]
    return saved.value if saved.valid and saved.value is not None else default_value(key, large=large)
  return DisplayPreferences(keep_screen_on_gpu_loading=keep_gpu, enabled=True, turn_off_screen=turn_off_screen,
                            parked_brightness=effective("ScreenBrightness"),
                            driving_brightness=effective("ScreenBrightnessOnroad"),
                            parked_timeout=effective("ScreenTimeout"),
                            driving_timeout=effective("ScreenTimeoutOnroad"), screen_off_minutes=screen_off_minutes,
                            retain_camera_saturation=retain_camera_saturation, **wake)
