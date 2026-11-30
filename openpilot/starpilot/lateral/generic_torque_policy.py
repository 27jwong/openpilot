"""Shared StarPilot torque shaping using the vehicle's own calibration and conversion."""

from numpy import interp

from opendbc.car.hyundai.values import CAR, HyundaiFlags
from opendbc.car.mazda.values import CAR as MAZDA_CAR

from openpilot.common.scalar_clip import clip_scalar
from openpilot.starpilot.lateral.controller_selection import generic_torque_supported
from openpilot.starpilot.lateral.hkg_torque_policy import HKGShapedTorquePolicy
from openpilot.starpilot.lateral.hkg_vehicle_shaping import get_hkg_canfd_base_friction_threshold
from openpilot.starpilot.lateral.torque_shaping import get_standard_friction_threshold

# CX-30 (GEN2, torque interceptor): the rack holds ~0.1 torque of Coulomb friction near centre. With the
# 0.30 ramp the friction feedforward only reaches full strength at 0.3 m/s^2 of error, so the integrator
# is left to wind through that friction and hunts it as a slow 0.1-0.2 Hz highway weave. The Stock
# controller's 0.20 ramp removed most of that weave in a closed-loop replay of ten CX-30 drives.
MAZDA_CX_30_FRICTION_THRESHOLD = 0.20


class GenericTorquePolicy(HKGShapedTorquePolicy):
  supported_cp = staticmethod(generic_torque_supported)

  def __init__(self, parent, cp):
    super().__init__(parent, cp)
    self.hkg_canfd = bool(cp.brand == 'hyundai' and cp.flags & HyundaiFlags.CANFD and
                          not cp.flags & HyundaiFlags.CANFD_ANGLE_STEERING)
    self.mazda_cx30 = bool(cp.brand == 'mazda' and cp.carFingerprint == MAZDA_CAR.MAZDA_CX_30)
    self.sportage_hda1 = bool(self.hkg_canfd and cp.carFingerprint == CAR.KIA_SPORTAGE_5TH_GEN and
                             cp.flags & HyundaiFlags.CANFD_CAMERA_SCC and not cp.flags & HyundaiFlags.CANFD_LKA_STEER_MSG)
    self.sportage_demand = 0.0
    self.sportage_driver_steering = False
    self.sportage_feedback_scale = 1.0

  def update(self, active, cs, vm, params, safety_limited, curvature, curvature_limited, delay):
    if self.sportage_hda1:
      self.sportage_demand = abs(curvature) * cs.vEgo ** 2
      self.sportage_driver_steering = cs.steeringPressed or self.previous_pressed
    return super().update(active, cs, vm, params, safety_limited, curvature, curvature_limited, delay)

  def friction_context(self, setpoint, jerk, measurement, speed):
    threshold, scale = self.friction(setpoint, jerk, speed)
    if not self.sportage_hda1 or self.sportage_driver_steering:
      self.sportage_feedback_scale = 1.0
      return threshold, scale
    demand = max(abs(setpoint), self.sportage_demand)
    jerk = abs(jerk)
    crawl = (interp(speed, (1., 3., 8., 12.), (0., 1., 1., 0.)) *
             interp(demand, (.15, .45), (1., 0.)) * interp(jerk, (.45, .80), (1., 0.)))
    highway = (interp(speed, (27.5, 29., 31., 34.), (0., 1., 1., 0.)) *
               interp(demand, (.25, .60), (1., 0.)) * interp(jerk, (.55, 1.), (1., 0.)))
    self.sportage_feedback_scale = 1. - .45 * crawl - .25 * highway
    return threshold, scale * (1. - .45 * crawl - .20 * highway)

  def pid_error_context(self, error, setpoint, speed):
    return error * self.sportage_feedback_scale

  def feedforward(self, value, setpoint, jerk, speed):
    return value

  def friction(self, setpoint, jerk, speed):
    if self.mazda_cx30:
      return MAZDA_CX_30_FRICTION_THRESHOLD, 1.0
    threshold = get_hkg_canfd_base_friction_threshold if self.hkg_canfd else get_standard_friction_threshold
    return threshold(speed), 1.0

  def output(self, value, setpoint, speed):
    return clip_scalar(value, -self.parent.steer_max, self.parent.steer_max)
