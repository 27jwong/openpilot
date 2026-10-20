#pragma once

static bool mazda_aol_enabled = false;
static bool mazda_aol_startup_pending = true;
// GEN2 (CX-30) steers through the torque interceptor on bus 1. It exposes neither the camera's LKAS state nor an EPS
// lockout flag, so only the cruise state and the gear gate AOL there; GEN1 keeps its four stock sources.
static bool mazda_aol_gen2 = false;
static bool mazda_aol_token = false;
static bool mazda_aol_neutral = false;
static bool mazda_aol_buttons_neutral = false;
static bool mazda_aol_cruise_neutral = false;
static bool mazda_aol_pending = false;
static bool mazda_aol_session = false;
static uint32_t mazda_aol_grant_ts = 0U;
static bool mazda_aol_requested = false;
static bool mazda_aol_owned = false;
static uint8_t mazda_aol_seen = 0U;
static uint8_t mazda_aol_sources = 0U;
static uint32_t mazda_aol_main_ts = 0U;
static uint32_t mazda_aol_gear_ts = 0U;
static uint32_t mazda_aol_eps_ts = 0U;
static uint32_t mazda_aol_cam_ts = 0U;
static uint32_t mazda_aol_accepted_ts = 0U;

static void mazda_aol_clear(void) {
  mazda_aol_token = false;
  mazda_aol_pending = false;
  mazda_aol_session = false;
  mazda_aol_neutral = false;
  mazda_aol_buttons_neutral = false;
  mazda_aol_cruise_neutral = false;
  mazda_aol_owned = false;
}

static void mazda_aol_reset(void) {
  mazda_aol_clear();
  mazda_aol_enabled = false;
  // Only the GEN1 profile waits for the camera's startup MAIN edge; GEN2 has no such bit.
  mazda_aol_startup_pending = !mazda_aol_gen2;
  mazda_aol_requested = false;
  mazda_aol_seen = 0U;
  mazda_aol_sources = 0U;
  mazda_aol_main_ts = 0U;
  mazda_aol_gear_ts = 0U;
  mazda_aol_eps_ts = 0U;
  mazda_aol_cam_ts = 0U;
  mazda_aol_accepted_ts = 0U;
  mazda_aol_grant_ts = 0U;
}

static bool mazda_aol_current(void) {
  const uint32_t now = microsecond_timer_get();
  const uint8_t required = mazda_aol_gen2 ? 3U : 15U;
  return ((mazda_aol_seen & required) == required) &&
    (safety_get_ts_elapsed(now, mazda_aol_main_ts) <= 300000U) &&
    (safety_get_ts_elapsed(now, mazda_aol_gear_ts) <= 300000U) &&
    (mazda_aol_gen2 || ((safety_get_ts_elapsed(now, mazda_aol_eps_ts) <= 300000U) &&
                        (safety_get_ts_elapsed(now, mazda_aol_cam_ts) <= 300000U)));
}

static void mazda_aol_request(uint8_t mask) {
  mazda_aol_requested |= mask != 0U;
}

// A physical grant may arrive before pandad's engaged heartbeat. It remains
// output-ineligible until a current host request from after this grant joins it.
static void mazda_aol_grant(void) {
  mazda_aol_startup_pending = false;
  mazda_aol_token = true;
  mazda_aol_pending = !safety.heartbeat_engaged;
  mazda_aol_session = safety.heartbeat_engaged;
  mazda_aol_grant_ts = microsecond_timer_get();
}

static uint8_t mazda_aol_request_mask(void) {
  uint8_t request = 0U;
  const uint32_t now = microsecond_timer_get();
  const uint32_t grant_age = safety_get_ts_elapsed(now, mazda_aol_grant_ts);
  const bool pending_expired = mazda_aol_pending && (grant_age > AOL_HOST_REQUEST_TIMEOUT_US);
  const bool expired = mazda_aol_requested &&
    (safety_get_ts_elapsed(now, safety.aol_host_request_ts) > AOL_HOST_REQUEST_TIMEOUT_US);
  if (safety.relay_malfunction || expired || pending_expired || safety.safety_rx_checks_invalid ||
      (mazda_aol_session && !safety.heartbeat_engaged) || !aol_rx_healthy() || !mazda_aol_current()) {
    mazda_aol_clear();
  } else if (!mazda_aol_startup_pending && safety.heartbeat_engaged && aol_rx_healthy() && mazda_aol_current()) {
    // Equal microsecond stamps cannot prove request-after-grant ordering.
    // Wait for a strictly later request; the original grant deadline stays fixed.
    const bool pending_ack = !mazda_aol_pending || ((safety.aol_host_axis_mask != 0U) &&
      (safety_get_ts_elapsed(now, safety.aol_host_request_ts) < grant_age));
    if (pending_ack) {
      mazda_aol_pending = false;
      mazda_aol_session = true;
      request = safety.aol_host_axis_mask;
    }
  } else {
  }
  return request;
}

static uint8_t mazda_aol_permission(void) {
  const uint8_t request = mazda_aol_request_mask();
  uint8_t permission = 0U;
  if (mazda_aol_gen2) {
    // GEN2 already steers and blends openpilot longitudinal at a standstill while cruise is engaged, so AOL adds only
    // its host handshake there. The latch that outlives cruise needs drive and main on, but not motion: the CX-30 steers
    // at a standstill through the torque interceptor, and withdrawing permission at a stop made the host drop the latch.
    const bool latched = mazda_aol_token && safety.acc_main_on && (mazda_aol_sources == 1U);
    if (safety.controls_allowed || latched) {
      permission = request & 1U;
    }
    if (safety.controls_allowed) {
      permission |= request & 2U;
    }
  } else if (safety.acc_main_on && safety.vehicle_moving && (mazda_aol_sources == 1U)) {
    if (safety.controls_allowed || mazda_aol_token) {
      permission = request & 1U;
    }
    if (safety.controls_allowed) {
      permission |= request & 2U;
    }
  } else {
  }
  return permission;
}

static void mazda_aol_optional_rx(const CANPacket_t *msg) {
  if (mazda_aol_enabled) {
    const uint32_t now = microsecond_timer_get();
    if (mazda_aol_gen2) {
      // GEAR on the camera-side bus, the same copy the host parses. Drive is 1..6; P, R, N and the shift transient are not.
      if (msg_matches(msg, 0x228U, 2U, 8U)) {
        const uint8_t gear = (msg->data[4] >> 1U) & 0xFU;
        mazda_aol_seen |= 2U;
        mazda_aol_gear_ts = now;
        mazda_aol_sources = (mazda_aol_sources & 6U) | (((gear >= 1U) && (gear <= 6U)) ? 1U : 0U);
      }
    } else if (msg_matches(msg, 0x228U, 0U, 8U)) {
      mazda_aol_seen |= 2U;
      mazda_aol_gear_ts = now;
      mazda_aol_sources = (mazda_aol_sources & 6U) | (((msg->data[0] & 7U) == 4U) ? 1U : 0U);
    } else if (msg_matches(msg, 0x241U, 0U, 8U)) {
      mazda_aol_seen |= 4U;
      mazda_aol_eps_ts = now;
      mazda_aol_sources = (mazda_aol_sources & 5U) | (GET_BIT(msg, 50U) ? 2U : 0U);
    } else if (msg_matches(msg, 0x243U, 2U, 8U)) {
      mazda_aol_seen |= 8U;
      mazda_aol_cam_ts = now;
      mazda_aol_sources = (mazda_aol_sources & 3U) | (GET_BIT(msg, 16U) ? 4U : 0U);
      if ((mazda_aol_sources & 4U) != 0U) {
        mazda_aol_clear();
        mazda_aol_startup_pending = false;
      }
    } else {
    }
  }
}

// A healthy main-off observation must precede the main-on edge that grants the token.
static void mazda_aol_main_changed(const CANPacket_t *msg) {
  if ((mazda_aol_session && !safety.heartbeat_engaged) || !aol_rx_healthy() || !mazda_aol_current() || safety.safety_rx_checks_invalid || ((mazda_aol_sources & 4U) != 0U)) {
    mazda_aol_clear();
  } else if (!safety.acc_main_on) {
    mazda_aol_clear();
    mazda_aol_startup_pending = false;
    mazda_aol_neutral = true;
  } else if (!mazda_aol_gen2 && mazda_aol_startup_pending && GET_BIT(msg, 3U)) {
    mazda_aol_startup_pending = false;
  } else if (!mazda_aol_gen2 && mazda_aol_startup_pending && safety.vehicle_moving && (mazda_aol_sources == 1U) && !safety.brake_pressed && !safety.gas_pressed &&
             ((safety.aol_host_axis_mask & 1U) != 0U) &&
             (safety_get_ts_elapsed(microsecond_timer_get(), safety.aol_host_request_ts) <= AOL_HOST_REQUEST_TIMEOUT_US)) {
    // Dom follows fresh MAIN at boot. Wait through physical restrictions,
    // then require a strictly later host ACK within the original deadline.
    mazda_aol_startup_pending = false;
    mazda_aol_grant();
    mazda_aol_pending = true;
    mazda_aol_session = false;
  } else if (mazda_aol_neutral) {
    mazda_aol_grant();
    mazda_aol_neutral = false;
  } else {
  }
}

static void mazda_aol_rx(const CANPacket_t *msg) {
  if (mazda_aol_enabled) {
    if (mazda_aol_gen2) {
      // CRUZE_STATE on the main bus: CRZ_STATE 0 is main off, anything else is available (1 ready, 2 engaged, 4 gas override).
      if (msg_matches(msg, 0x44AU, 0U, 8U)) {
        mazda_aol_seen |= 1U;
        mazda_aol_main_ts = microsecond_timer_get();
        safety.acc_main_on = (msg->data[0] & 0x70U) != 0U;
        mazda_aol_main_changed(msg);
      }
    } else if (msg_matches(msg, 0x21CU, 0U, 8U)) {
      mazda_aol_seen |= 1U;
      mazda_aol_main_ts = microsecond_timer_get();
      safety.acc_main_on = GET_BIT(msg, 17U);
      mazda_aol_main_changed(msg);
    } else if (msg_matches(msg, 0x9DU, 0U, 8U)) {
      // Mapped Cancel can request LAT only after the same fresh physical edge
      // and current host acknowledgment used by the other cruise buttons.
      const bool press = (msg->data[0] & 0x35U) != 0U;
      if ((mazda_aol_session && !safety.heartbeat_engaged) || !aol_rx_healthy() || !mazda_aol_current() || safety.safety_rx_checks_invalid || ((mazda_aol_sources & 4U) != 0U)) {
        mazda_aol_clear();
      } else if (!press) {
        mazda_aol_buttons_neutral = true;
      } else if (mazda_aol_buttons_neutral && safety.acc_main_on) {
        mazda_aol_grant();
        mazda_aol_buttons_neutral = false;
      } else {
      }
    } else {
    }
  }
}

// Observe the ordinary receiver's accepted cruise edge, not a host assertion.
// A healthy inactive observation is required; startup-active and held-active
// packets cannot create or restore an independent token after a disarming fault.
// On GEN2 a held accelerator does not block the token: SET with the pedal down engages as gas override (CRZ_STATE 4),
// which the ordinary receiver already accepts, and the token carries lateral only. Longitudinal permission still needs
// controls_allowed, which the ordinary gas checks own. Without this the host armed on that engage and the panda did not,
// so lateral ended at the first cancel. Same rule as Ford's cruise-edge token.
static void mazda_aol_engagement(const CANPacket_t *msg, bool cruise_engaged, bool normal_engagement) {
  if (mazda_aol_enabled && msg_matches(msg, mazda_aol_gen2 ? 0x44AU : 0x21CU, 0U, 8U)) {
    const bool request_current = !mazda_aol_requested ||
      (safety_get_ts_elapsed(microsecond_timer_get(), safety.aol_host_request_ts) <= AOL_HOST_REQUEST_TIMEOUT_US);
    const bool healthy = !(mazda_aol_session && !safety.heartbeat_engaged) && safety.acc_main_on && (mazda_aol_sources == 1U) &&
      !safety.brake_pressed && (mazda_aol_gen2 || !safety.gas_pressed) && !safety.relay_malfunction && !safety.safety_rx_checks_invalid &&
      request_current && aol_rx_healthy() && mazda_aol_current();
    if (!healthy) {
      mazda_aol_cruise_neutral = false;
    } else if (!cruise_engaged) {
      mazda_aol_cruise_neutral = true;
    } else {
      if (normal_engagement && mazda_aol_cruise_neutral) {
        mazda_aol_grant();
      }
      mazda_aol_cruise_neutral = false;
    }
  }
}

static void mazda_aol_tx_commit(const CANPacket_t *msg, bool accepted) {
  if (mazda_aol_enabled && msg_matches(msg, 0x243U, 0U, 8U)) {
    const unsigned int raw_torque = ((msg->data[0] & 15U) << 8U) | msg->data[1];
    const int torque = (int)raw_torque - 2048;
    mazda_aol_owned = accepted && (torque != 0) && ((mazda_aol_permission() & 1U) != 0U);
    mazda_aol_accepted_ts = microsecond_timer_get();
  }
}

static bool mazda_aol_fwd(int bus, int addr) {
  return mazda_aol_enabled && (bus == 2) && ((addr == 0x243) || (addr == 0x440)) &&
    mazda_aol_owned && ((mazda_aol_permission() & 1U) != 0U) &&
    (safety_get_ts_elapsed(microsecond_timer_get(), mazda_aol_accepted_ts) <= AOL_HOST_REQUEST_TIMEOUT_US);
}
