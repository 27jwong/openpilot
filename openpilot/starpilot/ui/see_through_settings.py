"""Saved choices of the see-through screen, for the comma's set-up page and for Galaxy."""

from collections.abc import Callable
import json
import math

from openpilot.common.hardware import HARDWARE
from openpilot.starpilot.ui.feature_settings_state import FeatureRow, FeatureSettingsRequest

PARAM = "SeeThroughScreen"
DISTANCE, EYE, RIGHT, DOWN = (f"{PARAM}:{name}" for name in ("distance", "eye", "right", "down"))
# distance: eyes to screen in cm; eye: -1 left, 0 between, 1 right; shift: how far the picture was dragged right and down in mm
DEFAULTS = {"enabled": False, "distance": 70, "eye": 0, "shift": (0.0, 0.0)}
DISTANCE_LIMITS = (40, 120)
SHIFT_LIMIT = 100
EYES = {-1: "Left Eye", 0: "Both Eyes", 1: "Right Eye"}


def supported() -> bool:
  """comma 3 and 3X only. It was measured on a 3X; the comma 3 has the same size of screen, the comma 4 is another device."""
  return HARDWARE.get_device_type() in ("tici", "tizi")


def read_settings(params) -> dict:
  return {**DEFAULTS, **(params.get(PARAM) or {})}


def _source(settings: dict) -> bytes:
  return json.dumps(settings, sort_keys=True).encode()


class SeeThroughOwner:
  """The set-up page's choices as Galaxy rows; numbers stand in for dragging the picture."""

  def __init__(self, params, authorized: Callable[[], bool]):
    self.params, self.authorized = params, authorized

  def rows(self) -> tuple[FeatureRow, ...]:
    if not supported():
      return ()
    saved = read_settings(self.params)
    source, allowed = _source(saved), self.authorized()

    def number(key, label, value, low, high, unit, default, reason):
      return FeatureRow(key, label, str(round(value)), source, step=1.0, minimum=low, maximum=high, unit=unit, available=allowed,
                        reason=reason, default_value=str(default))
    drag = "Easiest by dragging on the comma: System > Custom Display Settings > See-Through Screen, with the car off."
    return (
      FeatureRow(PARAM, "See-Through Screen", "On" if saved["enabled"] else "Off", source, ("Off", "On"), available=allowed, default_value="Off",
                 reason="While the comma's screen is off, it shows the part of the outside view that it blocks. " +
                        "The screen turns off with Turn Off Comma Screen or a Toggle Screen Off button."),
      number(DISTANCE, "See-Through Eye Distance", saved["distance"], *DISTANCE_LIMITS, "cm", DEFAULTS["distance"],
             "From your eyes to the comma's screen. Raise it if things look too small, lower it if they look too big."),
      FeatureRow(EYE, "See-Through Lined Up For", EYES[saved["eye"]], source, tuple(EYES.values()), available=allowed, default_value=EYES[0],
                 reason="One flat picture can only line up exactly for one eye. Both Eyes aims between them."),
      number(RIGHT, "See-Through Move Right", saved["shift"][0], -SHIFT_LIMIT, SHIFT_LIMIT, "mm", 0, f"Negative moves the picture left. {drag}"),
      number(DOWN, "See-Through Move Down", saved["shift"][1], -SHIFT_LIMIT, SHIFT_LIMIT, "mm", 0, f"Negative moves the picture up. {drag}"),
    )

  def apply(self, request: FeatureSettingsRequest) -> bool:
    saved = read_settings(self.params)
    if not supported() or not self.authorized() or request.expected != _source(saved):
      return False
    if request.key == PARAM and request.value in ("Off", "On"):
      change = {"enabled": request.value == "On"}
    elif request.key == EYE and request.value in EYES.values():
      change = {"eye": next(eye for eye, label in EYES.items() if label == request.value)}
    elif request.key in (DISTANCE, RIGHT, DOWN):
      low, high = DISTANCE_LIMITS if request.key == DISTANCE else (-SHIFT_LIMIT, SHIFT_LIMIT)
      try:
        value = float(request.value)
      except ValueError:
        return False
      if not math.isfinite(value) or not low <= value <= high:
        return False
      right, down = saved["shift"]
      change = ({"distance": round(value)} if request.key == DISTANCE else {"shift": [value, down] if request.key == RIGHT else [right, value]})
    else:
      return False
    wanted = {**saved, **change}
    try:
      self.params.put(PARAM, wanted, block=True)
    except (OSError, KeyError, TypeError, ValueError):
      return False
    return _source(read_settings(self.params)) == _source(wanted)
