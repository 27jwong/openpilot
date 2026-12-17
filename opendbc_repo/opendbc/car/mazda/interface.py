#!/usr/bin/env python3
from math import exp, fabs
import numpy as np

from opendbc.car import ACCELERATION_DUE_TO_GRAVITY, get_safety_config, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.interfaces import CarInterfaceBase, TorqueFromLateralAccelCallbackType, LateralAccelFromTorqueCallbackType
from opendbc.car.mazda.carcontroller import CarController
from opendbc.car.mazda.carstate import CarState
from opendbc.car.mazda import cx30_steer_table
from opendbc.car.mazda.values import CAR, LKAS_LIMITS, MazdaSafetyFlags, MazdaSafetyFlags, GEN1, GEN2, GEN3
from openpilot.common.params import Params

NON_LINEAR_TORQUE_PARAMS = {
  CAR.MAZDA_3_2019: (3.650, 1.0, 0.13, 0.3605),
  # CX-30 (GEN2): the constant term is the torque the curve sends at zero lateral accel (positive = right in this
  # space). At +0.023 the Stock controller's integrator held about -0.04 m/s^2 (town) / -0.12 (highway) on straights
  # over nine drives (11-25..11-30); at -0.02 it held +0.05 / +0.07 on the next two (12-01). 0.0 centres it.
  CAR.MAZDA_CX_30: (6.69417, 0.71168, 0.21504, 0.0),
  CAR.MAZDA_CX_30_2023: (5.5, 0.79999, 0.18244, 0.38763),
  CAR.MAZDA_CX_50: (3.8818, 0.6873, 0.0999, 0.3605),
}

# The power steering gives less assist at speed, so the CX-30 needs more torque per m/s^2 of cornering on the
# highway than in town. The curve above is the town curve; above HIGHWAY_TORQUE_CURVE_SPEEDS[1] the Stock steering
# controller uses this one instead, and blends the two torques linearly in between. Sized from how much the car
# actually turned for what was asked in steady curves (actual / requested lateral accel at 56-80 mph):
#   linear term 0.215 (one curve, 11-25..11-30): 0.91-0.92;  0.34 (12-01): 1.12-1.23;  0.265 interpolates to ~1.0,
# and matches the in-curve torque per m/s^2 the car used in both sets of drives (0.26-0.27). Town stays at ~1.00.
HIGHWAY_NON_LINEAR_TORQUE_PARAMS = {
  CAR.MAZDA_CX_30: (6.69417, 0.71168, 0.265, 0.0),
}
HIGHWAY_TORQUE_CURVE_SPEEDS = (20.0, 25.0)  # m/s, ~45 -> ~56 mph


def _siglin_torque(lateral_acceleration: float, params) -> float:
  a, b, c, d = params
  sig_input = a * lateral_acceleration
  sig = np.sign(sig_input) * (1 / (1 + exp(-fabs(sig_input))) - 0.5)
  return float((sig * b) + (lateral_acceleration * c) + d)

_CX5_EPS_SWAP_FW = {
  ('engine', 0x7E0): b'PX2H-188K2-E'.ljust(24, b'\x00'),
  ('transmission', 0x7E1): b'PYB2-21PS1-G'.ljust(24, b'\x00'),
  ('eps', 0x730): b'KSD5-3210X-C-00'.ljust(24, b'\x00'),
}


def _has_cx5_eps_swap(car_fw):
  observed = {(str(fw.ecu), fw.address, bytes(fw.fwVersion)) for fw in car_fw
              if fw.brand == 'mazda' and fw.bus == 0 and fw.subAddress == 0 and not fw.logging and
              (str(fw.ecu), fw.address) in _CX5_EPS_SWAP_FW}
  return observed == {(ecu, address, version) for (ecu, address), version in _CX5_EPS_SWAP_FW.items()}


class CarInterface(CarInterfaceBase):
  CarState = CarState
  CarController = CarController

  def get_lataccel_torque_siglin(self) -> float:

    def torque_from_lateral_accel_siglin_func(lateral_acceleration: float) -> float:
      # The "lat_accel vs torque" relationship is assumed to be the sum of "sigmoid + linear" curves
      # An important thing to consider is that the slope at 0 should be > 0 (ideally >1)
      # This has big effect on the stability about 0 (noise when going straight)
      non_linear_torque_params = NON_LINEAR_TORQUE_PARAMS.get(self.CP.carFingerprint)
      assert non_linear_torque_params, "The params are not defined"
      return _siglin_torque(lateral_acceleration, non_linear_torque_params)

    lataccel_values = np.arange(-8.0, 8.0, 0.01)
    torque_values = [torque_from_lateral_accel_siglin_func(x) for x in lataccel_values]
    assert min(torque_values) < -1 and max(torque_values) > 1, "The torque values should cover the range [-1, 1]"
    return torque_values, lataccel_values

  def torque_from_lateral_accel(self) -> TorqueFromLateralAccelCallbackType:
    if self.CP.carFingerprint in NON_LINEAR_TORQUE_PARAMS:
      torque_values, lataccel_values = self.get_lataccel_torque_siglin()

      def torque_from_lateral_accel_siglin(lateral_acceleration: float, torque_params: structs.CarParams.LateralTorqueTuning):
        return np.interp(lateral_acceleration, lataccel_values, torque_values)
      return torque_from_lateral_accel_siglin
    else:
      return self.torque_from_lateral_accel_linear

  def lateral_accel_from_torque(self) -> LateralAccelFromTorqueCallbackType:
    if self.CP.carFingerprint in NON_LINEAR_TORQUE_PARAMS:
      torque_values, lataccel_values = self.get_lataccel_torque_siglin()

      def lateral_accel_from_torque_siglin(torque: float, torque_params: structs.CarParams.LateralTorqueTuning):
        return np.interp(torque, torque_values, lataccel_values)
      return lateral_accel_from_torque_siglin
    else:
      return self.lateral_accel_from_torque_linear

  def torque_from_lateral_accel_at_speed(self):
    """Speed-aware conversion for the Stock torque controller: (lateral_acceleration, v_ego, torque_params, roll) ->
    torque. None for cars whose curve does not change with speed."""
    highway = HIGHWAY_NON_LINEAR_TORQUE_PARAMS.get(self.CP.carFingerprint)
    if highway is None:
      return None
    town_torque, lataccel_values = self.get_lataccel_torque_siglin()
    highway_torque = [_siglin_torque(x, highway) for x in lataccel_values]
    low, high = HIGHWAY_TORQUE_CURVE_SPEEDS

    def curve(lateral_acceleration: float, v_ego: float) -> float:
      weight = float(np.clip((v_ego - low) / (high - low), 0.0, 1.0))
      town = np.interp(lateral_acceleration, lataccel_values, town_torque)
      if weight == 0.0:
        return float(town)
      return float((1.0 - weight) * town + weight * np.interp(lateral_acceleration, lataccel_values, highway_torque))

    t = cx30_steer_table
    speeds, accels, table = np.array(t.SPEEDS), np.array(t.LATERAL_ACCELS), np.array(t.TORQUE)

    def torque_from_lateral_accel_cx30_table(lateral_acceleration: float, v_ego: float,
                                             torque_params: structs.CarParams.LateralTorqueTuning, roll: float = 0.0):
      # The controller has taken openpilot's full road-roll correction off; give back the share the car doesn't need.
      share = float(np.interp(v_ego, t.ROLL_SPEEDS, t.ROLL_FACTORS))
      lateral_acceleration += (1.0 - share) * ACCELERATION_DUE_TO_GRAVITY * roll
      if not accels[0] <= lateral_acceleration <= accels[-1]:
        return curve(lateral_acceleration, v_ego)  # the table hands back to the curves well before its edges
      v = float(np.clip(v_ego, speeds[0], speeds[-1]))
      i = int(np.clip(np.searchsorted(speeds, v) - 1, 0, len(speeds) - 2))
      f = (v - speeds[i]) / (speeds[i + 1] - speeds[i])
      return float((1.0 - f) * np.interp(lateral_acceleration, accels, table[i]) +
                   f * np.interp(lateral_acceleration, accels, table[i + 1]))
    return torque_from_lateral_accel_cx30_table


  @staticmethod
  def _get_params(ret: structs.CarParams, candidate, fingerprint, car_fw, alpha_long, is_release, docs) -> structs.CarParams:
    ret.brand = "mazda"
    ret.safetyConfigs = [get_safety_config(structs.CarParams.SafetyModel.mazda)]
    p = Params()

    ret.radarUnavailable = True
    ret.deprecated.enableBsm = True

    ret.dashcamOnly = False

    ret.steerActuatorDelay = 0.1
    ret.steerLimitTimer = 0.8

    CarInterfaceBase.configure_torque_tune(candidate, ret.lateralTuning)

    eps_swap = candidate == CAR.MAZDA_CX5 and _has_cx5_eps_swap(car_fw)
    # Both low-speed profiles still use the EPS LKAS_BLOCK signal in CarState.
    if candidate not in (CAR.MAZDA_CX5_2022, CAR.MAZDA_3_2019, CAR.MAZDA_CX_30, CAR.MAZDA_CX_50, CAR.MAZDA_3_2023, CAR.MAZDA_CX_30_2023) and not eps_swap:
      ret.minSteerSpeed = LKAS_LIMITS.DISABLE_SPEED * CV.KPH_TO_MS

    ret.centerToFront = ret.wheelbase * 0.41

    if p.get_bool("ManualTransmission"):
      ret.flags |= MazdaSafetyFlags.MANUAL_TRANSMISSION.value
      ret.transmissionType = structs.CarParams.TransmissionType.manual
    else:
      ret.transmissionType = structs.CarParams.TransmissionType.automatic

    if candidate in GEN1:
      ret.safetyConfigs[0].safetyParam |= MazdaSafetyFlags.GEN1.value
      if p.get_bool("TorqueInterceptorEnabled"): # Torque Interceptor Installed
        ret.flags |= MazdaSafetyFlags.TORQUE_INTERCEPTOR.value
        ret.safetyConfigs[0].safetyParam |= MazdaSafetyFlags.TORQUE_INTERCEPTOR.value
        ret.minSteerSpeed = 0.0
        ret.steerAtStandstill = True
      if p.get_bool("RadarInterceptorEnabled"): # Radar Interceptor Installed
        ret.flags |= MazdaSafetyFlags.RADAR_INTERCEPTOR.value
        ret.safetyConfigs[0].safetyParam |= MazdaSafetyFlags.RADAR_INTERCEPTOR.value
        ret.alphaLongitudinalAvailable = alpha_long
        ret.openpilotLongitudinalControl = True
        ret.radarUnavailable = False
        ret.deprecated.startingState = True
        ret.longitudinalTuning.deprecated.kpBP = [0., 5., 30.]
        ret.longitudinalTuning.deprecated.kpV = [1.3, 1.0, 0.7]
        ret.longitudinalTuning.kiBP = [0., 5., 20., 30.]
        ret.longitudinalTuning.kiV = [0.36, 0.23, 0.17, 0.1]
      if p.get_bool("NoMRCC"): # No Mazda Radar Cruise Control; Missing CRZ_CTRL signal
        ret.flags |= MazdaSafetyFlags.NO_MRCC.value
        ret.safetyConfigs[0].safetyParam |= MazdaSafetyFlags.NO_MRCC.value
      if p.get_bool("NoFSC"):  # No Front Sensing Camera
        ret.flags |= MazdaSafetyFlags.NO_FSC.value
        ret.safetyConfigs[0].safetyParam |= MazdaSafetyFlags.NO_FSC.value

      ret.steerActuatorDelay = 0.1

    if candidate in GEN2:
      ret.safetyConfigs[0].safetyParam |= MazdaSafetyFlags.GEN2.value
      ret.alphaLongitudinalAvailable = alpha_long
      ret.openpilotLongitudinalControl = True
      ret.stopAccel = -.5
      ret.deprecated.vEgoStarting = .2
      ret.longitudinalActuatorDelay = 0.35 # gas is 0.25s and brake looks like 0.5
      ret.longitudinalTuning.deprecated.kpBP = [0., 5., 35.]
      ret.longitudinalTuning.deprecated.kpV = [0.0, 0.0, 0.0]
      ret.longitudinalTuning.kiBP = [0., 35.]
      ret.longitudinalTuning.kiV = [0.1, 0.1]
      ret.deprecated.startingState = True
      # lagd starts from this + 0.2 and has never reached 'estimated' on this layout, so this is the delay
      # that is applied. 0.25 gives the 0.45 s the legacy branch learned on this car (0.43-0.47).
      ret.steerActuatorDelay = 0.25
      ret.steerAtStandstill = True

      if candidate == CAR.MAZDA_CX_30:
        # Non-stock tire size: 2285mm rolling circumference against the 2179mm the wheel
        # speed sensors assume, so the car under-reports speed by ~4.9%. Correcting vEgoRaw
        # here puts vEgo/aEgo in the true ground-speed frame, which matters less for the
        # long PI gains (a scale error is absorbed into them) than for locationd, paramsd,
        # lagd and torqued, which all observe vEgo and were being biased by it. carstate
        # divides the factor back out for vEgoCluster so the UI still matches the dash.
        ret.wheelSpeedFactor = 2285 / 2179

    if candidate in GEN3:
      ret.safetyConfigs[0].safetyParam |= MazdaSafetyFlags.GEN3.value
      ret.alphaLongitudinalAvailable = False
      ret.openpilotLongitudinalControl = False
      if p.get_bool("ManualTransmission"):
        ret.flags |= MazdaSafetyFlags.MANUAL_TRANSMISSION.value
    return ret
