from openpilot.system.ui.lib.multilang import tr_noop
from opendbc.car.hyundai.values import CAR, HyundaiFlags

WARNING = tr_noop("On this Carnival, blind-spot warning, rear cross-traffic warning and factory automatic emergency braking " +
                  "are off for the whole drive while Alpha Longitudinal is on. The dash may show warnings for them. " +
                  "Check your mirrors and blind spots yourself, and always be ready to brake.")
CARDS = ("WARNING: blind-spot and rear cross-traffic warnings will be OFF for the whole drive",
         "WARNING: factory Automatic Emergency Braking (AEB) will be OFF. Always be ready to brake.")
DETAILS = "\n".join(("Use alpha openpilot longitudinal control instead of stock ACC.",
                     "WARNING: blind-spot and rear cross-traffic warnings will be OFF",
                     "WARNING: factory Automatic Emergency Braking will be OFF",
                     "They stay off for the whole drive. Always be ready to brake."))


def applies(fingerprint, flags) -> bool:
  return str(fingerprint) in (CAR.KIA_CARNIVAL_2025, CAR.KIA_CARNIVAL_HEV_4TH_GEN) and bool(int(flags) & HyundaiFlags.CANFD_LKA_STEER_MSG)


def applies_to_capability(capability) -> bool:
  return bool(capability and len(capability) > 2 and applies(capability[0], capability[2]))
