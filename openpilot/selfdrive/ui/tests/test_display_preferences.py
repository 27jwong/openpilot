"""Native Device policy with saved display choices and no hardware calls."""

from types import SimpleNamespace as NS
import tempfile
import unittest
from unittest.mock import Mock, patch

from openpilot.common.params import Params
from openpilot.selfdrive.ui import ui_state as module
from openpilot.system.ui.lib.application import MouseEvent, MousePos
from openpilot.starpilot.ui.display_preferences import SCREEN_OFF, SCREEN_OFF_MINUTES, WAKE_ACTIONS, read_preferences


class DisplayDeviceTests(unittest.TestCase):
  def setUp(self):
    temporary = tempfile.TemporaryDirectory()
    self.addCleanup(temporary.cleanup)
    self.params = Params(temporary.name)
    self.state = NS(params=self.params, started=False, ignition=False, light_sensor=-1,
                    projection_read_only=False, sm=NS(valid={}, alive={}))
    self.patches = [patch.object(module, "ui_state", self.state),
                    patch.object(module.gui_app, "big_ui", return_value=True),
                    patch.object(module.HARDWARE, "set_display_power"),
                    patch.object(module.HARDWARE, "set_screen_brightness")]
    for guard in self.patches:
      guard.start()
      self.addCleanup(guard.stop)
    filter_guard = patch.object(module.FirstOrderFilter, "update", autospec=True,
                                side_effect=lambda _filter, value: value)
    self.filter_update = filter_guard.start()
    self.addCleanup(filter_guard.stop)
    self.device = module.Device()

  def test_absent_master_matches_existing_auto_and_timeout_policy(self):
    self.device._refresh_display_preferences()
    self.assertFalse(self.device._display_preferences.enabled)
    self.assertEqual(self.device.interactive_timeout, 30)
    self.device._update_brightness()
    self.assertEqual(self.device._brightness_target, module.BACKLIGHT_OFFROAD)
    self.state.started = self.state.ignition = True
    self.state.light_sensor = 100
    self.assertEqual(self.device.interactive_timeout, 10)
    self.device._update_brightness()
    self.assertEqual(self.device._brightness_target, 100)
    self.device._awake = False
    self.device._update_brightness()
    self.assertEqual(self.device._brightness_target, 0)

  def test_manual_target_uses_existing_filter_and_wake_zero(self):
    self.params.put_bool("StarPilotDisplayPreferencesEnabled", True, block=True)
    self.params.put("ScreenBrightness", 40, block=True)
    self.params.put("ScreenBrightnessOnroad", 75, block=True)
    self.params.put("ScreenTimeout", 45, block=True)
    self.params.put("ScreenTimeoutOnroad", 20, block=True)
    self.device._refresh_display_preferences()
    self.assertEqual(self.device.interactive_timeout, 45)
    self.device._update_brightness()
    self.filter_update.assert_called_with(self.device._brightness_filter, 40)
    self.state.started = self.state.ignition = True
    self.assertEqual(self.device.interactive_timeout, 20)
    self.device._update_brightness()
    self.filter_update.assert_called_with(self.device._brightness_filter, 75)
    self.device._awake = False
    self.device._update_brightness()
    self.assertEqual(self.device._brightness_target, 0)
    self.device.set_override_interactive_timeout(7)
    self.assertEqual(self.device.interactive_timeout, 7)

  def test_bounded_reads_invalidation_and_ignition_transition(self):
    with patch.object(module, "read_preferences", wraps=read_preferences) as reads, \
         patch.object(module.time, "monotonic", side_effect=[10.0, 10.2, 11.1, 11.2]):
      self.device._refresh_display_preferences()
      self.device._refresh_display_preferences()
      self.assertEqual(reads.call_count, 1)
      self.device._refresh_display_preferences()
      self.assertEqual(reads.call_count, 2)
      self.device.invalidate_display_preferences()
      self.device._refresh_display_preferences()
      self.assertEqual(reads.call_count, 3)
    self.params.put_bool("StarPilotDisplayPreferencesEnabled", True, block=True)
    self.device.invalidate_display_preferences()
    self.device._refresh_display_preferences()
    self.device._interaction_time = 1
    with patch.object(self.device, "_reset_interactive_timeout", wraps=self.device._reset_interactive_timeout) as reset, \
         patch.object(module.time, "monotonic", return_value=100.):
      self.state.ignition = True
      self.device._update_wakefulness()
      reset.assert_called_once()
      self.assertEqual(self.device._interaction_time, 130.)
    self.assertTrue(self.device.awake)

  def test_forced_offroad_uses_parked_timeout_with_live_ignition(self):
    for saved in (False, True):
      with self.subTest(saved=saved):
        self.params.put_bool("StarPilotDisplayPreferencesEnabled", saved, block=True)
        self.params.put("ScreenTimeout", 5, block=True)
        self.params.put("ScreenTimeoutOnroad", 20, block=True)
        self.state.started = self.state.ignition = True
        device = module.Device()
        callback = Mock()
        device.add_interactive_timeout_callback(callback)
        with patch.object(device, "_start_brightness_thread"), \
             patch.object(module, "PC", False), \
             patch.object(module.gui_app, "_mouse_events", []), \
             patch.object(module.gui_app, "set_should_render"), \
             patch.object(module.time, "monotonic", return_value=100.) as clock:
          device.update()
          self.assertTrue(device.awake)
          self.state.started = False  # hardwared force-offroad, physical ignition remains ON.
          clock.return_value = 101.
          device.update()
          self.assertTrue(self.state.ignition)
          self.assertEqual(device.interactive_timeout, 5 if saved else 30)
          self.assertEqual(device._interaction_time, 106. if saved else 131.)
          self.assertTrue(device.awake)
          clock.return_value = 140.
          device.update()
          self.assertFalse(device.awake)
          module.HARDWARE.set_display_power.assert_called_with(False)
          callback.assert_called_once()
          clock.return_value = 140.1
          device.update()
          self.assertFalse(device.awake)
          self.assertEqual(device._brightness_target, 0)
          callback.assert_called_once()
          module.gui_app.mouse_events.append(MouseEvent(MousePos(0., 0.), 0, True, False, True, 141.))
          clock.return_value = 141.
          device.update()
          self.assertTrue(device.awake)
          module.HARDWARE.set_display_power.assert_called_with(True)
          module.gui_app.mouse_events.clear()
          self.state.started = True
          clock.return_value = 142.
          device.update()
          self.assertTrue(device.awake)
          self.assertEqual(device.interactive_timeout, 20 if saved else 10)
          clock.return_value = 200.
          device.update()
          self.assertTrue(device.awake)  # Effective onroad remains awake after its UI timeout.

  def test_invalid_saved_values_fail_to_existing_auto_policy(self):
    self.params.put_bool("StarPilotDisplayPreferencesEnabled", True, block=True)
    self.params.put("ScreenBrightnessOnroad", 0, block=True)
    saved = read_preferences(self.params, large=True)
    self.assertTrue(saved.enabled)
    self.assertEqual(saved.driving_brightness, 101)
    self.params.put("ScreenTimeoutOnroad", 999, block=True)
    self.assertEqual(read_preferences(self.params, large=True).driving_timeout, 10)

  def test_screen_off_timeout_single_tap_wake_and_critical_alerts(self):
    for large in (True, False):
      with self.subTest(large=large), patch.object(module.gui_app, "big_ui", return_value=large):
        self.state.sm = NS(valid={}, alive={})
        self.device = module.Device()
        self._check_screen_off_timeout_single_tap_wake_and_critical_alerts(large)

  def _check_screen_off_timeout_single_tap_wake_and_critical_alerts(self, large):
    self.params.put_bool(SCREEN_OFF, True, block=True)
    self.state.started = self.state.ignition = True
    with patch.object(self.device, "_start_brightness_thread"), \
         patch.object(module.gui_app, "_mouse_events", []), \
         patch.object(module.gui_app, "set_should_render") as render, \
         patch.object(module.time, "monotonic", return_value=100.) as clock:
      self.device.update()
      self.assertTrue(self.device.awake)
      self.assertEqual(self.device.interactive_timeout, 10 if large else 5)
      clock.return_value = 106.
      self.device.update()
      self.assertEqual(self.device.awake, large)
      clock.return_value = 111.
      self.device.update()
      self.assertFalse(self.device.awake)
      self.assertEqual(self.device._brightness_target, 0)
      render.assert_called_with(False)
      module.HARDWARE.set_display_power.assert_called_with(False)
      gui_events = module.gui_app.mouse_events
      gui_events.append(MouseEvent(MousePos(0., 0.), 0, True, False, True, 112.))
      clock.return_value = 112.
      self.device.update()
      self.assertTrue(self.device.awake)
      self.assertGreater(self.device._brightness_target, 0)
      self.assertEqual(gui_events, [])  # Wake press cannot activate an underlying button.
      render.assert_called_with(True)
      gui_events.append(MouseEvent(MousePos(0., 0.), 0, False, True, False, 112.1))
      clock.return_value = 112.1
      self.device.update()
      self.assertEqual(gui_events, [])  # Wake release is consumed too.
      clock.return_value = 123.
      self.device.update()
      self.assertFalse(self.device.awake)
      alert = NS(alertStatus=module.log.SelfdriveState.AlertStatus.critical)
      class Messages(dict):
        valid = {"selfdriveState": True}
        alive = {"selfdriveState": True}
      self.state.sm = Messages(selfdriveState=alert)
      self.device.update()
      self.assertTrue(self.device.awake)
      alert.alertStatus = module.log.SelfdriveState.AlertStatus.normal
      clock.return_value = 124.
      self.device.update()
      self.assertTrue(self.device.awake)
      clock.return_value = 134.
      self.device.update()
      self.assertFalse(self.device.awake)
      self.assertTrue(self.device.toggle_screen_off())  # Existing controller shortcut also wakes automatic sleep.
      self.assertTrue(self.device.awake)
      clock.return_value = 155.
      self.device.update()
      self.assertFalse(self.device.awake)
      self.state.started = False
      self.device.update()
      self.assertTrue(self.device.awake)

  def test_screen_off_setting_changes_wake_and_use_saved_driving_timeout(self):
    self.params.put_bool("StarPilotDisplayPreferencesEnabled", True, block=True)
    self.params.put("ScreenTimeoutOnroad", 20, block=True)
    self.params.put_bool(SCREEN_OFF, True, block=True)
    self.state.started = self.state.ignition = True
    with patch.object(self.device, "_start_brightness_thread"), \
         patch.object(module.gui_app, "_mouse_events", []), \
         patch.object(module.gui_app, "set_should_render"), \
         patch.object(module.time, "monotonic", return_value=100.) as clock:
      self.device.update()
      clock.return_value = 111.
      self.device.update()
      self.assertTrue(self.device.awake)
      clock.return_value = 121.
      self.device.update()
      self.assertFalse(self.device.awake)
      self.params.put_bool(SCREEN_OFF, False, block=True)
      self.device.invalidate_display_preferences()
      self.device.update()
      self.assertTrue(self.device.awake)
      clock.return_value = 200.
      self.device.update()
      self.assertTrue(self.device.awake)

  def test_saved_settings_leave_a_sleeping_screen_off_and_extend_a_lit_one(self):
    self.params.put_bool("StarPilotDisplayPreferencesEnabled", True, block=True)
    self.params.put_bool(SCREEN_OFF, True, block=True)
    for started in (False, True):
      with self.subTest(started=started), \
           patch.object(self.device, "_start_brightness_thread"), \
           patch.object(module, "PC", False), \
           patch.object(module.gui_app, "_mouse_events", []) as touches, \
           patch.object(module.gui_app, "set_should_render"), \
           patch.object(module.time, "monotonic") as clock:
        def at(now, clock=clock):
          clock.return_value = now
          self.device.update()
          return self.device.awake

        timeout = "ScreenTimeoutOnroad" if started else "ScreenTimeout"
        base = 1000. if started else 100.
        self.state.started = self.state.ignition = started
        self.params.put(timeout, 20, block=True)
        self.assertTrue(at(base))
        self.params.put_bool("RetainCameraSaturation", not started, block=True)
        self.assertTrue(at(base + 15.))
        self.assertTrue(at(base + 34.))  # Still lit: the change restarted its time.
        self.assertFalse(at(base + 36.))
        self.params.put(timeout, 40, block=True)
        self.assertFalse(at(base + 38.))
        touches.append(MouseEvent(MousePos(0, 0), 0, True, False, True, base + 50.))
        self.assertTrue(at(base + 50.))
        touches.clear()
        self.assertTrue(at(base + 89.))  # The new time counts from the next wake.
        self.assertFalse(at(base + 91.))

  def test_separate_minutes_timer_wakes_on_actions_without_delaying_interaction_timeout(self):
    self.params.put_bool(SCREEN_OFF, True, block=True)
    self.params.put(SCREEN_OFF_MINUTES, 1, block=True)
    self.state.started = self.state.ignition = True
    status = module.log.SelfdriveState.AlertStatus
    state = NS(state=NS(raw=0), active=False, alertType="", alertStatus=status.normal, alertSize=None)
    axis = NS(lateralActive=False, longitudinalActive=False)

    class Messages(dict):
      valid = {"selfdriveState": True, "aolAxisState": True}
      alive = {"selfdriveState": True}

    self.state.sm = Messages(selfdriveState=state)
    callback = Mock()
    self.device.add_interactive_timeout_callback(callback)
    with (patch.object(self.device, "_start_brightness_thread"),
          patch.object(module.gui_app, "_mouse_events", []),
          patch.object(module.gui_app, "set_should_render"),
          patch.object(module, "current_axis", return_value=axis),
          patch.object(module.time, "monotonic", return_value=100.) as clock):
      self.device.update()
      clock.return_value = 111.
      self.device.update()
      callback.assert_called_once()
      self.assertTrue(self.device.awake)
      clock.return_value = 160.
      self.device.update()
      self.assertFalse(self.device.awake)
      state.state.raw = 1
      clock.return_value = 161.
      self.device.update()
      self.assertTrue(self.device.awake)
      clock.return_value = 221.
      self.device.update()
      self.assertFalse(self.device.awake)
      axis.lateralActive = True
      clock.return_value = 222.
      self.device.update()
      self.assertTrue(self.device.awake)
      clock.return_value = 282.
      self.device.update()
      self.assertFalse(self.device.awake)
      state.alertType = "newAlert"
      clock.return_value = 283.
      self.device.update()
      self.assertTrue(self.device.awake)
      self.assertTrue(self.device.toggle_screen_off())
      state.state.raw = 0
      self.device.update()
      self.assertFalse(self.device.awake)
      state.alertStatus = status.critical
      self.device.update()
      self.assertTrue(self.device.awake)

  def test_wake_condition_holds_the_screen_then_the_usual_timer_runs_without_delaying_menus(self):
    status = module.log.SelfdriveState.AlertStatus
    state = NS(state=NS(raw=0), active=False, enabled=False, alertType="", alertStatus=status.normal, alertSize=None)
    car = NS(vEgo=20., vEgoCluster=20., leftBlinker=False, rightBlinker=False, steeringPressed=False, gasPressed=False, brakePressed=False,
             regenBraking=False, cruiseState=NS(enabled=False))

    class Messages(dict):
      valid = alive = {"selfdriveState": True, "carState": True}

    self.state.sm = Messages(selfdriveState=state, carState=car)
    self.state.is_metric = self.state.has_longitudinal_control = False
    self.state.started = self.state.ignition = True
    self.params.put_bool(SCREEN_OFF, True, block=True)
    self.params.put_bool("ScreenWakeTurnSignal", True, block=True)
    for minutes, hold in ((0, 10.), (1, 60.)):
      with self.subTest(minutes=minutes):
        self.params.put(SCREEN_OFF_MINUTES, minutes, block=True)
        self.device = module.Device()
        callback = Mock()
        self.device.add_interactive_timeout_callback(callback)
        with (patch.object(self.device, "_start_brightness_thread"),
              patch.object(module.gui_app, "_mouse_events", []),
              patch.object(module.gui_app, "set_should_render"),
              patch.object(module.time, "monotonic", return_value=100.) as clock):
          def at(now):
            clock.return_value = now
            self.device.update()
            return self.device.awake
          self.assertTrue(at(100.))
          self.assertFalse(at(161.))
          callback.assert_called_once()
          car.leftBlinker = True
          self.assertTrue(at(170.))
          self.assertTrue(at(300.))
          car.leftBlinker = False
          self.assertTrue(at(300. + hold - .1))
          self.assertFalse(at(300. + hold + .1))
          callback.assert_called_once()  # Waking is not a touch: an open menu closes when it always did.
          car.leftBlinker = True
          self.assertTrue(at(400.))
          self.device.toggle_screen_off()
          self.assertFalse(at(401.))  # The driver's own Screen Off wins.
          state.alertStatus = status.critical
          self.assertTrue(at(402.))
          state.alertStatus = status.normal
          car.leftBlinker = False

  def driving_screen(self, **saved):
    """A drive whose screen has already turned off by itself; at(time) says whether it is on."""
    status, size = module.log.SelfdriveState.AlertStatus, module.log.SelfdriveState.AlertSize
    drive = NS(state=NS(raw=0), active=False, enabled=False, alertType="", alertStatus=status.normal, alertSize=size.none)
    car = NS(vEgo=20., vEgoCluster=20., leftBlinker=False, rightBlinker=False, steeringPressed=False, gasPressed=False, brakePressed=False,
             regenBraking=False, cruiseState=NS(enabled=False))

    class Messages(dict):
      valid = alive = {"selfdriveState": True, "carState": True}

    self.state.sm = Messages(selfdriveState=drive, carState=car)
    self.state.is_metric = self.state.has_longitudinal_control = False
    self.state.started = self.state.ignition = True
    self.params.put_bool(SCREEN_OFF, True, block=True)
    for key, value in saved.items():
      self.params.put(key, value, block=True)
    self.device = module.Device()
    guards = [patch.object(self.device, "_start_brightness_thread"), patch.object(module.gui_app, "_mouse_events", []),
              patch.object(module.gui_app, "set_should_render"), patch.object(module, "PC", False)]
    clock_guard = patch.object(module.time, "monotonic", return_value=100.)
    clock = clock_guard.start()
    self.addCleanup(clock_guard.stop)
    for guard in guards:
      guard.start()
      self.addCleanup(guard.stop)

    def at(now, tap=False):
      clock.return_value = now
      module.gui_app.mouse_events[:] = [MouseEvent(MousePos(0., 0.), 0, True, False, True, now)] if tap else []
      self.device.update()
      return self.device.awake
    return at, drive, car

  def test_a_condition_turns_the_screen_off_early_but_not_while_it_is_in_use(self):
    at, _, car = self.driving_screen(OnroadScreenOffMinutes=5, ScreenWakeSpeedAction=2, ScreenWakeSpeed=5)
    self.assertTrue(at(100.))
    self.assertTrue(at(120.))
    car.vEgoCluster = 0.01
    self.assertFalse(at(121.))
    self.assertTrue(at(130., tap=True))  # Still slow: a tap keeps its full time.
    self.assertTrue(at(429.))
    self.assertFalse(at(431.))
    car.vEgoCluster = 20.
    self.assertFalse(at(432.))
    self.assertTrue(at(440., tap=True))
    car.vEgoCluster = 0.01
    self.assertTrue(at(445.))
    self.assertFalse(at(451.))

  def test_engagement_and_alerts_are_separate_choices_and_red_alerts_always_win(self):
    status, size = module.log.SelfdriveState.AlertStatus, module.log.SelfdriveState.AlertSize
    at, drive, _ = self.driving_screen(OnroadScreenOffMinutes=1, ScreenWakeEngagement=2, ScreenWakeAlerts=1)
    self.assertTrue(at(100.))
    self.assertTrue(at(115.))
    drive.state.raw, drive.active, drive.alertType = 1, True, "enable/buttonEnable"  # A chime, no text.
    self.assertFalse(at(116.))
    drive.alertType, drive.alertSize = "laneChange", size.small
    self.assertTrue(at(120.))
    self.assertFalse(at(181.))
    self.params.put("ScreenWakeAlerts", 0, block=True)
    self.assertFalse(at(183.))
    drive.alertType, drive.alertStatus = "steerSaturated", status.userPrompt
    self.assertFalse(at(184.))
    self.params.put("ScreenWakeAlerts", 2, block=True)
    drive.alertType, drive.alertStatus = "takeover", status.critical
    self.assertTrue(at(186.))
    self.assertTrue(at(200.))

  def test_all_conditions_without_effect_leave_only_the_timer_taps_and_red_alerts(self):
    at, drive, car = self.driving_screen(OnroadScreenOffMinutes=1, **dict.fromkeys(WAKE_ACTIONS, 0))
    self.assertTrue(at(100.))
    drive.state.raw, drive.active, car.leftBlinker, car.vEgoCluster = 1, True, True, 0.01
    self.assertTrue(at(159.))
    self.assertFalse(at(161.))
    drive.state.raw, drive.active = 0, False
    self.assertFalse(at(162.))
    self.assertTrue(at(170., tap=True))

  def test_the_start_and_end_of_a_drive_can_leave_or_darken_the_screen(self):
    for action, wakes, stays in ((1, True, True), (0, False, True), (2, False, False)):
      with self.subTest(action=action):
        at, _, _ = self.driving_screen(OnroadScreenOffMinutes=1, ScreenWakeDriveStart=action, ScreenWakeDriveEnd=action)
        self.assertEqual(at(100.), stays)
        self.assertFalse(at(165.))
        self.state.started = self.state.ignition = False
        self.assertEqual(at(166.), wakes)
        self.assertFalse(at(200.))
        self.state.started = self.state.ignition = True
        self.assertEqual(at(300.), wakes)
        self.assertTrue(at(301., tap=True))
        self.state.started = self.state.ignition = False
        self.assertEqual(at(302.), stays)
        self.assertTrue(at(303., tap=True))

  def test_started_transition_refreshes_saved_profile_without_worker_restart(self):
    self.params.put_bool("StarPilotDisplayPreferencesEnabled", True, block=True)
    self.params.put("ScreenBrightnessOnroad", 80, block=True)
    with patch.object(self.device, "_start_brightness_thread") as start, \
         patch.object(module, "read_preferences", wraps=read_preferences) as reads:
      self.device.update()
      self.device.update()
      self.assertEqual(reads.call_count, 1)
      self.state.started = self.state.ignition = True
      self.device.update()
      self.assertEqual(reads.call_count, 2)
      self.assertEqual(self.filter_update.call_args.args[-1], 80)
      self.assertEqual(start.call_count, 3)

  def test_parked_timeout_callback_and_ignition_wake(self):
    self.params.put_bool("StarPilotDisplayPreferencesEnabled", True, block=True)
    self.params.put("ScreenTimeout", 5, block=True)
    self.device._refresh_display_preferences()
    callback = Mock()
    self.device.add_interactive_timeout_callback(callback)
    self.device._interaction_time = 1
    with patch.object(module, "PC", False), patch.object(module.gui_app, "set_should_render") as render:
      self.device._update_wakefulness()
      callback.assert_called_once()
      self.assertFalse(self.device.awake)
      render.assert_called_with(False)
      self.state.ignition = True
      self.device._update_wakefulness()
      self.assertTrue(self.device.awake)
      render.assert_called_with(True)
