from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

import openpilot.selfdrive.ui.ui_state as native
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.starpilot.ui import see_through as st
from openpilot.starpilot.ui.display_preferences import DisplayPreferences
from openpilot.system.ui.lib import application
from openpilot.system.ui.lib.application import MouseEvent, MousePos

FRAME = (1928, 1208)
WIDE = (0.0002, 0.001, -0.0165)
ROAD = (0.004, 0.062, 0.01)
HEIGHT = 1.24


def camera_pixel(point):
  """Where the wide camera sees a device-frame point: pixels from the middle grow evenly with the angle."""
  forward, right, down = rot_from_euler(WIDE) @ (point - st.WIDE_LENS)
  angle = np.arctan2(np.hypot(right, down), forward)
  return np.array(FRAME) / 2 + st.WIDE_FOCAL * angle * np.array([right, down]) / np.hypot(right, down)


def drawn_at(eye, spot, shift=(0, 0), travel=0.0, turn=0.0):
  """The wide camera pixel the shader draws at a spot of the screen (metres right and down of its middle)."""
  rows, start, closeness = st.lines_of_sight(eye, shift, WIDE, ROAD, HEIGHT, travel, turn)
  screen = np.array([spot[0] / st.SCREEN_SIZE[0] + 0.5, spot[1] / st.SCREEN_SIZE[1] + 0.5, 1.0])
  right, down, forward = rows @ screen + max(closeness @ screen, 0.0) * start
  return np.array(FRAME) / 2 + st.WIDE_FOCAL * np.arctan2(np.hypot(right, down), forward) * np.array([right, down]) / np.hypot(right, down)


def behind(eye, spot, distance=None):
  """The point the eye sees through a spot of the screen: that far ahead, or on the road."""
  ray = np.array([0.0, *spot]) - eye
  road_down = rot_from_euler(ROAD)[:, 2]
  return eye + ray * ((distance - eye[0]) / ray[0] if distance else (HEIGHT - road_down @ eye) / (road_down @ ray))


@pytest.mark.parametrize("face", [st.TYPICAL_FACE, (0.0, 0.01), (0.25, 0.05), (-0.16, -0.05)])
@pytest.mark.parametrize("spot", [(0, 0), (-0.068, -0.034), (0.068, 0.034)])
def test_picture_lines_up_with_the_road(face, spot):
  eye = st.eye_position(face, 0.7, 0)
  road = behind(eye, spot)
  if road[0] > 0:  # not above the horizon
    assert np.allclose(drawn_at(eye, spot), camera_pixel(road), atol=1e-6)
  for distance in (8.0, 1000.0):
    assert np.linalg.norm(drawn_at(eye, spot) - camera_pixel(behind(eye, spot, distance))) < st.WIDE_FOCAL * np.radians(1.0)


@pytest.mark.parametrize("turn", [-0.03, 0.0, 0.03])
def test_an_old_picture_is_moved_with_the_car(turn):
  eye = st.eye_position(st.TYPICAL_FACE, 0.7, 0)
  road = behind(eye, (0, 0))
  forward, _, road_down = rot_from_euler(ROAD).T
  # The same bit of road from where the car was: farther ahead, and to the right of a car that has turned right since.
  before = road + forward * 1.5 + np.cross(road_down * turn, road + forward * 1.5)
  assert np.linalg.norm(drawn_at(eye, (0, 0), travel=1.5, turn=turn) - camera_pixel(before)) < 1.0
  assert np.linalg.norm(drawn_at(eye, (0, 0)) - camera_pixel(before)) > 10.0


def test_a_shorter_distance_draws_things_smaller():
  """What the setup page's hint says about + and -."""
  width = {}
  for distance in (0.6, 0.7):
    eye = st.eye_position(st.TYPICAL_FACE, distance, 0)
    width[distance] = np.linalg.norm(drawn_at(eye, (0.068, 0)) - drawn_at(eye, (-0.068, 0)))
  assert width[0.6] > 1.1 * width[0.7]  # more of the scene squeezed onto the same screen


def test_dragging_moves_the_picture():
  eye = st.eye_position(st.TYPICAL_FACE, 0.7, 0)
  assert np.allclose(drawn_at(eye, (0.01, -0.005), shift=(10, -5)), drawn_at(eye, (0, 0)))

  page = st.SeeThroughSetup.__new__(st.SeeThroughSetup)
  page._rect, page._settings, page._drag_from, page._save = SimpleNamespace(y=0, width=2160, height=1080), dict(st.DEFAULTS), None, Mock()

  def touch(x, y, pressed=False, released=False):
    page._handle_mouse_event(MouseEvent(MousePos(x, y), 0, pressed, released, not released, 1.0))
  touch(500, 500, pressed=True)
  touch(600, 480)
  page._save.assert_not_called()
  touch(657, 460, released=True)
  assert page._settings["shift"] == pytest.approx([10, -2.5], abs=0.1)
  page._save.assert_called_once()
  touch(500, 1000, pressed=True)  # on the buttons
  touch(900, 1000, released=True)
  assert page._settings["shift"] == pytest.approx([10, -2.5], abs=0.1)


def test_eye_is_where_the_driver_sits():
  eye = st.eye_position(st.TYPICAL_FACE, 0.7, 0)
  assert eye[0] < -0.5 and eye[1] < -0.2 and eye[2] < 0  # behind the screen, to its left, above it
  assert np.linalg.norm(eye) == pytest.approx(0.7, abs=0.05)
  left, right = (st.eye_position(st.TYPICAL_FACE, 0.7, side) for side in (-1, 1))
  assert np.allclose(right - left, [0, 0.063, 0])
  leaning_right = st.eye_position((0.1, -0.049), 0.7, 0)
  assert leaning_right[1] > eye[1]


@pytest.fixture
def sleeper(monkeypatch):
  hardware, view = Mock(), Mock()
  view.ready.return_value = True
  app = SimpleNamespace(mouse_events=[], target_fps=20, big_ui=lambda: True, set_should_render=Mock(), set_dim=Mock())
  drive = SimpleNamespace(alertStatus=native.log.SelfdriveState.AlertStatus.normal, state=SimpleNamespace(raw=0), active=False, alertType="")
  messages = Mock(valid={"selfdriveState": True}, alive={"selfdriveState": True}, __getitem__=lambda _, key: drive)
  state = SimpleNamespace(started=True, ignition=True, light_sensor=50.0, chestnut_loading=False, sm=messages, projection_read_only=False)
  monkeypatch.setattr(native, "HARDWARE", hardware)
  monkeypatch.setattr(native, "gui_app", app)
  monkeypatch.setattr(native, "ui_state", state)
  monkeypatch.setattr(native, "PC", False)
  device = native.Device()
  device.sleep_view = view
  device._screen_off_started = device._ignition = True
  device._interaction_time = 1e12
  device._display_preferences = DisplayPreferences()

  def step():
    device._update_wakefulness()
    device._update_brightness()
  step()
  device.toggle_screen_off()
  step()
  return SimpleNamespace(device=device, view=view, app=app, drive=drive, state=state, step=step,
                         power=lambda: hardware.set_display_power.call_args.args[0])


def test_standby_is_lit_but_still_asleep(sleeper):
  assert not sleeper.device.awake and sleeper.power() and sleeper.device._last_brightness > 0
  sleeper.app.set_should_render.assert_called_with(False)


def test_one_tap_wakes_and_presses_nothing(sleeper):
  for down in (True, False):
    sleeper.app.mouse_events[:] = [MouseEvent(MousePos(1, 1), 0, down, not down, down, 1.0)]
    sleeper.step()
    assert sleeper.device.awake and not sleeper.device.sleep_lit and sleeper.app.mouse_events == []


def test_critical_alert_and_shortcut_wake(sleeper):
  sleeper.drive.alertStatus = native.log.SelfdriveState.AlertStatus.critical
  sleeper.step()
  assert sleeper.device.awake
  sleeper.drive.alertStatus = native.log.SelfdriveState.AlertStatus.normal
  sleeper.device.toggle_screen_off()
  assert not sleeper.device.awake
  sleeper.device.toggle_screen_off()
  assert sleeper.device.awake


def test_dark_without_a_picture_and_after_the_drive(sleeper):
  sleeper.view.ready.return_value = False
  sleeper.step()
  assert not sleeper.power() and sleeper.device._last_brightness == 0
  sleeper.view.ready.return_value = True
  sleeper.step()
  assert sleeper.power() and sleeper.device._last_brightness > 0
  sleeper.state.started = False
  sleeper.device._interaction_time, sleeper.device._prev_timed_out = 1.0, True
  sleeper.step()
  assert not sleeper.device.awake and not sleeper.power() and sleeper.device._last_brightness == 0


def test_sleeping_loop_draws_the_view_instead_of_the_page(monkeypatch):
  monkeypatch.setattr(application, "PC", False)
  monkeypatch.setattr(application.rl, "window_should_close", Mock(side_effect=[False, False, True]))
  slept = Mock()
  monkeypatch.setattr(application.time, "sleep", slept)
  app = application.GuiApplication()
  app._mouse = Mock(get_events=Mock(return_value=[]))
  page = Mock()
  app._nav_stack = [page]
  app.sleep_view = Mock(draw_asleep=Mock(side_effect=[True, False]))
  app.set_should_render(False)
  assert list(app.render()) == [(False, 0.0, 0.0)] * 2
  assert slept.call_count == 1  # only the dark frame needs pacing
  page.render.assert_not_called()


def test_a_broken_picture_goes_dark_for_good(monkeypatch):
  monkeypatch.setattr(st.device, "sleep_lit", True, raising=False)
  view = st.SeeThrough()
  view.use({**st.DEFAULTS, "enabled": True})
  assert view.draw_asleep(2160, 1080)  # there is no camera window yet
  assert view._failed and not view.ready()


def test_head_is_held_while_the_face_is_hidden(monkeypatch):
  face = SimpleNamespace(faceProb=0.95, facePosition=[0.1, 0.0], facePositionStd=[0.001, 0.001])
  messages = {"driverStateV2": SimpleNamespace(leftDriverData=face, rightDriverData=None), "driverMonitoringState": SimpleNamespace(isRHD=False)}
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(sm=Mock(alive={"driverStateV2": True}, __getitem__=lambda _, key: messages[key])))
  view = st.SeeThrough()
  view._track_face()
  assert view.face_seen and [f.x for f in view._face] == [0.1, 0.0]
  face.faceProb, face.facePosition = 0.08, [0.15, 0.02]
  view._track_face()
  assert not view.face_seen and [f.x for f in view._face] == [0.1, 0.0]


def test_dark_when_openpilot_goes_silent(monkeypatch):
  messages = Mock(recv_time={"selfdriveState": 100.0})
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(sm=messages))
  monkeypatch.setattr(st.time, "monotonic", lambda: now)
  view = st.SeeThrough()
  view.poll = lambda: True
  now = 100.5
  view.use({**st.DEFAULTS, "enabled": True})
  assert view.ready()
  now = 101.2
  view.use({**st.DEFAULTS, "enabled": True})
  assert not view.ready()


@pytest.mark.parametrize("reading, light", [(98.0, 1.0), (35.0, 0.5), (0.0, 0.0), (-1, 0.0)])
def test_picture_fades_out_at_night(monkeypatch, reading, light):
  monkeypatch.setattr(st, "rl", Mock())
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(light_sensor=reading))
  monkeypatch.setattr(st.device, "sleep_lit", True, raising=False)
  view = st.SeeThrough()
  view.draw = Mock()
  assert view.draw_asleep(2160, 1080)
  assert view.draw.call_args.args[1] == pytest.approx(light)


def test_motion_since_the_picture(monkeypatch):
  monkeypatch.setattr(st.time, "CLOCK_BOOTTIME", 7, raising=False)
  monkeypatch.setattr(st.time, "clock_gettime_ns", lambda _: 2_060_000_000, raising=False)
  messages = {"modelV2": SimpleNamespace(orientationRate=SimpleNamespace(z=[0.2, 0.3])), "carState": SimpleNamespace(vEgo=20.0)}
  sm = Mock(alive={"modelV2": True, "carState": True}, __getitem__=lambda _, key: messages[key])
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(sm=sm))
  assert st.SeeThrough._motion_since(2_000_000_000) == pytest.approx((2.0, 0.02))
  messages["carState"].vEgo = 30.0  # highway traffic keeping pace stays where it is; turning still counts
  assert st.SeeThrough._motion_since(2_000_000_000) == pytest.approx((0.0, 0.02))
  sm.alive = {"modelV2": False, "carState": False}
  assert st.SeeThrough._motion_since(2_000_000_000) == (0.0, 0.0)
