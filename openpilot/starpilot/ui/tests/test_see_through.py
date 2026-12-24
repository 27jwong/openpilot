import json
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

import openpilot.selfdrive.ui.ui_state as native
from openpilot.common.params import Params
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.starpilot.ui import see_through as st, see_through_settings as saved_settings
from openpilot.starpilot.ui.display_preferences import DisplayPreferences
from openpilot.starpilot.ui.feature_settings_state import FeatureSettingsRequest, FeatureSettingsState
from openpilot.system.ui.lib import application
from openpilot.system.ui.lib.application import MouseEvent, MousePos

FRAME = (1928, 1208)
WIDE = (0.0002, 0.001, -0.0165)
ROAD = (0.004, 0.062, 0.01)
ROAD_AXES = rot_from_euler(ROAD)  # columns: ahead, right, down


def camera_pixel(point):
  """Where the wide camera sees a device-frame point: pixels from the middle grow evenly with the angle."""
  forward, right, down = rot_from_euler(WIDE) @ (point - st.WIDE_LENS)
  angle = np.arctan2(np.hypot(right, down), forward)
  return np.array(FRAME) / 2 + st.WIDE_FOCAL * angle * np.array([right, down]) / np.hypot(right, down)


def drawn_at(eye, spot, shift=(0, 0), travel=0.0, turned=(0.0, 0.0, 0.0)):
  """The wide camera pixel the shader draws at a spot of the screen (metres right and down of its middle)."""
  rows = st.lines_of_sight(eye, shift, WIDE, ROAD, travel, turned)
  screen = np.array([spot[0] / st.SCREEN_SIZE[0] + 0.5, spot[1] / st.SCREEN_SIZE[1] + 0.5, 1.0])
  right, down, forward = rows @ screen
  return np.array(FRAME) / 2 + st.WIDE_FOCAL * np.arctan2(np.hypot(right, down), forward) * np.array([right, down]) / np.hypot(right, down)


def behind(eye, spot, distance=st.SCENE_DISTANCE):
  """The point the eye sees through a spot of the screen, that far ahead along the road."""
  ray = np.array([0.0, *spot]) - eye
  return eye + ray * distance / (ROAD_AXES[:, 0] @ ray)


@pytest.mark.parametrize("face", [st.TYPICAL_FACE, (0.0, 0.01), (0.25, 0.05), (-0.16, -0.05)])
@pytest.mark.parametrize("spot", [(0, 0), (-0.068, -0.034), (0.068, 0.034)])
def test_picture_lines_up_with_the_scene(face, spot):
  eye = st.eye_position(face, 0.7, 0)
  assert np.allclose(drawn_at(eye, spot), camera_pixel(behind(eye, spot)), atol=1e-6)
  for distance in (10.0, 1000.0):
    assert np.linalg.norm(drawn_at(eye, spot) - camera_pixel(behind(eye, spot, distance))) < st.WIDE_FOCAL * np.radians(1.0)


@pytest.mark.parametrize("turned", [(0, 0, 0), (0, 0, 0.03), (0, 0, -0.03), (0, 0.02, 0), (0, -0.02, 0), (0.02, 0, 0), (0.01, -0.01, 0.02)])
def test_an_old_picture_is_moved_with_the_car(turned):
  eye = st.eye_position(st.TYPICAL_FACE, 0.7, 0)
  ahead = behind(eye, (0, 0)) + ROAD_AXES[:, 0] * 1.5
  # The same thing from where the car was: farther ahead, right of a car that has since turned right, above one that has since tipped up.
  before = ahead + np.cross(turned, ahead)
  assert np.linalg.norm(drawn_at(eye, (0, 0), travel=1.5, turned=turned) - camera_pixel(before)) < 1.0
  assert np.linalg.norm(drawn_at(eye, (0, 0)) - camera_pixel(before)) > 4.0


@pytest.mark.parametrize("ahead, right", [(8, 3.5), (12, 5), (20, 8)])
@pytest.mark.parametrize("speed", [0, 15, 22])
def test_upright_things_stay_upright_at_speed(ahead, right, speed):
  """Drawn as flat road, they leaned by up to 30 degrees."""
  eye = st.eye_position(st.TYPICAL_FACE, 0.7, 0)
  travel = speed * 0.1
  post = ROAD_AXES @ [[ahead + travel] * 2, [right] * 2, [-0.6, 0.8]]
  (top, bottom), spots = (camera_pixel(end) for end in post.T), np.linspace(-0.2, 0.2, 801)
  found = []
  for down in (-0.034, 0.034):  # where the picture of the post crosses the top and the bottom of the screen
    x, y = np.array([drawn_at(eye, (spot, down), travel=travel) for spot in spots]).T
    found.append(spots[np.argmin(np.abs(x - (top[0] + (y - top[1]) * (bottom[0] - top[0]) / (bottom[1] - top[1]))))])
  assert abs(np.degrees(np.arctan2(found[1] - found[0], 0.068))) < 4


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


@pytest.fixture
def display_page(monkeypatch):
  from openpilot.starpilot.ui import runtime_app
  from openpilot.starpilot.ui.presentation import Profile
  from openpilot.starpilot.ui.settings_state import Destination
  from openpilot.starpilot.ui.shell import ShellMode
  state = SimpleNamespace(offroad=True, saved=None, device="tizi")
  state.pushed = Mock()
  ui = SimpleNamespace(is_offroad=lambda: state.offroad, params=SimpleNamespace(get=lambda _: state.saved), engaged=False)
  monkeypatch.setattr(st, "ui_state", ui)
  monkeypatch.setattr(saved_settings, "HARDWARE", SimpleNamespace(get_device_type=lambda: state.device))
  monkeypatch.setattr(st, "gui_app", SimpleNamespace(push_widget=state.pushed))
  monkeypatch.setattr(st, "_setup_page", lambda: "set-up page")
  session = runtime_app.StarShellSession.__new__(runtime_app.StarShellSession)
  session.profile, session._mode, session.selected = Profile.LARGE, ShellMode.SETTINGS, Destination.SYSTEM
  session.display_page, session.display_edit_key, session.display_scroll, session.input = "display", None, 0, Mock()
  rows = tuple(st.FeatureRow(key, key, "Off") for key in ("ScreenOff", st.SCREEN_OFF_MINUTES, "Last"))
  session.display_snapshot = lambda: FeatureSettingsState(page="display", rows=rows, parked=True)
  session.power_snapshot = session.map_snapshot = FeatureSettingsState
  state.keys = lambda: [row.key for row in session.system_snapshot().rows]
  state.row = lambda: next(row for row in session.system_snapshot().rows if row.key == st.PARAM)
  state.tap = lambda row: session._display_ui(runtime_app.FeatureUiAction("open", row))
  return state


def test_settings_row_opens_the_set_up_page(display_page):
  assert display_page.keys() == ["ScreenOff", st.SCREEN_OFF_MINUTES, st.PARAM, "Last"]
  assert display_page.row().value == "Off" and display_page.row().available
  display_page.saved = {"enabled": True}
  assert display_page.row().value == "On"
  display_page.tap(display_page.row())
  display_page.pushed.assert_called_once_with("set-up page")


def test_set_up_needs_the_car_off_even_with_settings_open(display_page):
  parked_row = display_page.row()
  display_page.offroad = False
  assert not display_page.row().available
  for row in (display_page.row(), parked_row):  # also when the car was started between drawing and tapping
    display_page.tap(row)
  display_page.pushed.assert_not_called()


@pytest.mark.parametrize("device, offered", [("tici", True), ("tizi", True), ("mici", False), ("pc", False)])
def test_only_on_the_comma_3_and_3x(display_page, device, offered):
  display_page.device = device
  assert (st.PARAM in display_page.keys()) == offered
  st.open_setup()
  assert display_page.pushed.called == offered


class SavedSettings:
  """Params as far as these settings use them: what is put comes back as JSON would."""

  def __init__(self, saved=None):
    self.saved = saved

  def get(self, _):
    return self.saved

  def put(self, _, value, block=False):
    self.saved = json.loads(json.dumps(value))


@pytest.fixture
def galaxy(monkeypatch, tmp_path):
  """Galaxy's own preview-and-confirm path, on a comma 3X."""
  from openpilot.starpilot.galaxy import settings as galaxy_settings
  monkeypatch.setattr(saved_settings, "HARDWARE", SimpleNamespace(get_device_type=lambda: "tizi"))
  params = Params(str(tmp_path))
  params.put(st.PARAM, {"enabled": True, "distance": 70, "eye": 0, "shift": [40.15, 60.0]}, block=True)
  context = SimpleNamespace(sample=lambda: galaxy_settings.AuthorityContext(True, None, None))
  gateway = galaxy_settings.SettingsGateway(params, context)
  empty = SimpleNamespace(snapshot=lambda *_, **__: FeatureSettingsState(page="display"))
  gateway._display_owner = gateway._appearance_owner = lambda *_, **__: empty

  def save(label, value):
    page = gateway.page("display", "session", b"1")
    index = next(i for i, row in enumerate(page["rows"]) if row["label"] == label)
    intent = gateway.preview(page["view"], index, 0, "session", b"1", value=value)
    return gateway.confirm(intent["intent"], "session", b"1")

  def rows():
    return {row["label"]: row["value"] for row in gateway.page("display", "session", b"1")["rows"]}
  return SimpleNamespace(params=params, save=save, rows=rows, error=galaxy_settings.SettingsChanged)


def test_galaxy_shows_and_saves_the_same_settings(galaxy):
  assert galaxy.rows() == {"See-Through Screen": "On", "See-Through Eye Distance": "70", "See-Through Lined Up For": "Both Eyes",
                           "See-Through Move Right": "40", "See-Through Move Down": "60"}
  for label, value in (("See-Through Screen", "Off"), ("See-Through Eye Distance", 82), ("See-Through Lined Up For", "Right Eye"),
                       ("See-Through Move Down", -12)):
    assert galaxy.save(label, value)
  assert galaxy.params.get(st.PARAM) == {"enabled": False, "distance": 82, "eye": 1, "shift": [40.15, -12.0]}  # what was not touched is kept exactly
  for label, value in (("See-Through Eye Distance", 121), ("See-Through Move Right", -101), ("See-Through Lined Up For", "Third Eye")):
    with pytest.raises(galaxy.error):
      galaxy.save(label, value)


def test_galaxy_does_not_overwrite_a_newer_change(galaxy):
  owner = saved_settings.SeeThroughOwner(galaxy.params, lambda: True)
  shown = owner.rows()[0]
  galaxy.params.put(st.PARAM, {"enabled": True, "shift": [1.0, 2.0]}, block=True)  # dragged on the comma in the meantime
  assert not owner.apply(FeatureSettingsRequest(shown.key, shown.source, "Off"))
  assert galaxy.params.get(st.PARAM) == {"enabled": True, "shift": [1.0, 2.0]}


@pytest.mark.parametrize("device, offered", [("tici", True), ("tizi", True), ("mici", False)])
def test_galaxy_offers_it_only_on_the_comma_3_and_3x(monkeypatch, device, offered):
  monkeypatch.setattr(saved_settings, "HARDWARE", SimpleNamespace(get_device_type=lambda: device))
  owner = saved_settings.SeeThroughOwner(params := SavedSettings(), lambda: True)
  assert bool(owner.rows()) == offered
  request = FeatureSettingsRequest(st.PARAM, saved_settings._source(st.read_settings(params)), "On")
  assert owner.apply(request) == offered and bool(params.saved) == offered


def test_set_up_page_follows_galaxy(monkeypatch):
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(params=SavedSettings({"distance": 70}), ignition=False))
  monkeypatch.setattr(st.time, "monotonic", lambda: now)
  monkeypatch.setattr(st, "see_through", Mock())
  page = st.SeeThroughSetup.__new__(st.SeeThroughSetup)
  page._drag_from, now = None, 10.0
  page._read()
  st.ui_state.params.saved = {"distance": 90}
  now = 10.6
  page._prepare()
  assert page._settings["distance"] == 90 and st.see_through.use.call_args.args[0]["distance"] == 90
  page._save(eye=1)
  assert st.ui_state.params.saved["distance"] == 90 and st.ui_state.params.saved["eye"] == 1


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
  view.poll = lambda: True
  monkeypatch.setattr(st, "rl", Mock())
  assert view.draw_asleep(2160, 1080)  # there is no camera window yet
  assert view._failed and not view.ready()


@pytest.fixture
def pictured(monkeypatch):
  """A see-through view that has a camera picture."""
  monkeypatch.setattr(st, "rl", Mock())
  monkeypatch.setattr(st, "camera_alignment", lambda: ([0.0, 0.0, 0.0], ROAD))
  monkeypatch.setattr(st.time, "CLOCK_BOOTTIME", 7, raising=False)
  monkeypatch.setattr(st.time, "clock_gettime", lambda _: 2.0, raising=False)
  view = st.SeeThrough()
  view.use({**st.DEFAULTS, "enabled": True})
  view._listen = Mock()
  view._motion = lambda taken, shown: (0.0, np.zeros(3))
  view._window = Mock(frame=SimpleNamespace(width=1928, height=1208), client=SimpleNamespace(timestamp_sof=1_900_000_000))
  view.poll = lambda: not view._failed
  return view


def test_a_failed_picture_gives_the_screen_back(pictured):
  assert pictured.prepare() and not pictured._failed
  pictured._window._render_egl.side_effect = RuntimeError
  assert not pictured.prepare() and pictured._failed
  assert st.rl.begin_texture_mode.call_count == st.rl.end_texture_mode.call_count == 2


@pytest.fixture
def panel(monkeypatch, pictured):
  """The comma 3X's screen library: a frame is drawn off-screen too, and ending any off-screen drawing leads back to the bare panel,
  which the finished frame then covers."""
  state = SimpleNamespace(target="panel", frame=[], shown=[])

  def aim(target):
    state.target = target

  def begin():
    state.target, state.frame = "frame", []

  def end():
    state.target = "panel"
    state.shown.append(state.frame)

  def drawing(name):
    return lambda *_, **__: state.frame.append(name) if state.target == "frame" else None
  rl = st.rl
  rl.begin_drawing, rl.end_drawing = begin, end
  rl.Rectangle = lambda x, y, width, height: SimpleNamespace(x=x, y=y, width=width, height=height)
  rl.begin_texture_mode, rl.end_texture_mode = (lambda _: aim("small")), (lambda: aim("panel"))
  rl.draw_texture_pro, rl.draw_rectangle_rec = drawing("picture"), drawing("band")
  monkeypatch.setattr(st, "gui_label", drawing("text"))
  return state


def test_the_picture_reaches_a_sleeping_screen(monkeypatch, panel, pictured):
  monkeypatch.setattr(st, "gui_app", SimpleNamespace(target_fps=20))
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(light_sensor=98.0))
  monkeypatch.setattr(st.device, "sleep_lit", True, raising=False)
  assert pictured.draw_asleep(2160, 1080)
  assert panel.shown == [["picture"]] * 3


def test_the_picture_and_buttons_reach_the_set_up_page(monkeypatch, panel, pictured):
  app = application.GuiApplication()
  monkeypatch.setattr(st, "gui_app", app)
  monkeypatch.setattr(st, "device", Mock())
  monkeypatch.setattr(st, "live_params", Mock())
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(params=SavedSettings(), ignition=False))
  monkeypatch.setattr(st, "see_through", pictured)
  page = st.SeeThroughSetup.__new__(st.SeeThroughSetup)
  page._children, page._drag_from, page._live = [], None, False
  page._switch = page._eye = page._closer = page._farther = page._recenter = page._done = Mock()
  page.show_event()
  for prepare in tuple(app._render_prepare):
    prepare()
  st.rl.begin_drawing()
  page._render(SimpleNamespace(x=0, y=0, width=2160, height=1080))
  st.rl.end_drawing()
  assert panel.shown == [["picture", "band", "text", "band", "text"]]
  page.hide_event()
  assert not app._render_prepare


def test_head_is_held_while_the_face_is_hidden(monkeypatch):
  face = SimpleNamespace(faceProb=0.95, facePosition=[0.1, 0.0], facePositionStd=[0.001, 0.001])
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(sm={"driverMonitoringState": SimpleNamespace(isRHD=False)}))
  monkeypatch.setattr(st.messaging, "drain_sock_raw", lambda _: [])
  view = st.SeeThrough()
  view._sm = Mock(updated={"driverStateV2": True, "deviceMotion": False}, logMonoTime={"driverStateV2": 10_000_000_000},
                  __getitem__=lambda *_: SimpleNamespace(leftDriverData=face, rightDriverData=None))
  view._listen()
  assert view.face_seen and np.allclose(view._head.at(10.1), [0.1, 0.0], atol=0.01)
  face.faceProb, face.facePosition = 0.08, [0.15, 0.02]
  view._sm.logMonoTime["driverStateV2"] = 10_050_000_000
  view._listen()
  assert not view.face_seen and np.allclose(view._head.at(12.0), [0.1, 0.0], atol=0.001)


def test_a_moving_head_is_met_where_it_will_be():
  head, rng = st.Head(), np.random.default_rng(0)
  for i in range(40):  # 0.2 units a second is about 30 cm/s
    head.add(i / 20, (0.2 * i / 20, 0.0))
    for k in range(3):
      shown = head.at(i / 20 + 0.08 + k / 60)
  assert shown[0] == pytest.approx(0.2 * (39 / 20 + 0.08 + 2 / 60), abs=0.005)  # 0.045 without looking ahead at today's delays

  still, drawn = st.Head(), []
  for i in range(200):
    still.add(i / 20, np.array([0.1, 0.0]) + rng.normal(0, 0.0003, 2))
    drawn += [still.at(i / 20 + 0.08 + k / 60)[0] for k in range(3)]
  assert np.std(drawn[60:]) < 0.00035  # no shakier than the measurements


def test_turning_carries_on_and_forgets_the_gyros_offset():
  turning, rate, offset = st.Turning(), np.array([0.01, -0.2, 0.3]), np.array([0.013, 0.016, 0.036])
  assert np.array_equal(turning.between(0.0, 0.1), np.zeros(3))
  for i in range(104):
    turning.add(i / 104, -(rate + offset)[::-1])
    if i % 5 == 0:
      turning.correct(i / 104, rate)
  last = 103 / 104
  assert np.allclose(turning.between(last - 0.05, last + 0.04), rate * 0.09, atol=1e-6)
  assert np.array_equal(turning.between(last - 0.05, last + 0.3), np.zeros(3))  # the gyro has gone quiet
  assert np.array_equal(turning.between(last - 5.0, last), np.zeros(3))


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
  view.prepare = Mock(return_value=False)
  assert view.draw_asleep(2160, 1080)
  assert view.prepare.call_args.args == (pytest.approx(light),)


def test_one_ui_cycle_is_several_smooth_frames(monkeypatch):
  monkeypatch.setattr(st, "rl", rl := Mock())
  monkeypatch.setattr(st, "gui_app", SimpleNamespace(target_fps=20))
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(light_sensor=98.0))
  monkeypatch.setattr(st.device, "sleep_lit", True, raising=False)
  view = st.SeeThrough()
  view.draw, view.prepare = Mock(), Mock(side_effect=[True, False, True])  # a stale picture is not shown
  assert view.draw_asleep(2160, 1080)
  assert rl.end_drawing.call_count == 3 and view.draw.call_count == 2
  assert [c.args[0] for c in rl.set_target_fps.call_args_list] == [60, 20]  # the awake UI keeps its own pace


def test_motion_since_the_picture(monkeypatch):
  messages = {"carState": SimpleNamespace(vEgo=20.0)}
  sm = Mock(alive={"carState": True}, __getitem__=lambda _, key: messages[key])
  monkeypatch.setattr(st, "ui_state", SimpleNamespace(sm=sm))
  view = st.SeeThrough()
  view._turning = Mock(between=Mock(return_value="turned"))
  assert view._motion(2.0, 2.07) == (pytest.approx(1.4), "turned")
  assert view._motion(2.0, 2.1)[0] == view._motion(2.0, 2.05)[0]  # or cars alongside shake: they slide on, then snap back
  messages["carState"].vEgo = 30.0  # highway traffic keeping pace stays where it is; turning still counts
  assert view._motion(2.0, 2.1) == (pytest.approx(0.0), "turned")
  sm.alive = {"carState": False}
  assert view._motion(2.0, 2.1) == (0.0, "turned")
