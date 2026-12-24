"""See-through standby: a sleeping comma 3 or 3X shows the piece of road it hides from the driver.

Distances are metres in the device frame (x forward, y right, z down) from the middle of the screen.
"""

from collections import deque
from functools import cache
import time

import numpy as np

from openpilot.cereal import log, messaging
from openpilot.cereal.visionipc import VisionStreamType
from msgq.visionipc import VisionIpcClient
from openpilot.common.swaglog import cloudlog
from openpilot.common.transformations.camera import view_frame_from_device_frame
from openpilot.common.transformations.orientation import rot_from_euler
from openpilot.selfdrive.ui.onroad.cameraview import CameraView
from openpilot.selfdrive.ui.ui_state import device, live_params, ui_state
from openpilot.starpilot.schema_cache import get_cache
from openpilot.starpilot.ui.display_preferences import SCREEN_OFF_MINUTES
from openpilot.starpilot.ui.feature_settings_state import FeatureRow
from openpilot.starpilot.ui.raylib import rl
from openpilot.starpilot.ui.see_through_settings import DEFAULTS, DISTANCE_LIMITS, EYES, PARAM, SHIFT_LIMIT, read_settings, supported
from openpilot.system.ui.lib.application import FontWeight, MouseEvent, MousePos, TextAlignment, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.label import gui_label

# comma 3X, measured from photos of the device (about 2 mm)
SCREEN_SIZE = (0.137, 0.068)
WIDE_LENS = np.array([0.02, -0.0395, -0.0185])
CABIN_LENS = np.array([0.0, 0.0, 0.045])
WIDE_FOCAL = 605.0  # pixels per radian: a fisheye, fitted on recorded turns; DEVICE_CAMERAS' flat lens is degrees off out here
FACE_SCALE = np.array([1928, 1208]) / 598.0  # facePosition to slope, as in selfdrive/monitoring/policy.py
EASE = 0.02  # seconds over which the picture follows each new face position
EYES_ABOVE_FACE = 0.035  # the tracked point is about the nose tip
HALF_EYE_SPACING = 0.0315
# Everything is drawn as if it stood this far ahead. Treating the lower part as flat road instead made poles and trees lean, by about
# 20 degrees at 30 mph, and lined recorded pictures up a little worse (typically 6.0 mm off instead of 4.8, at 7-45 mph).
SCENE_DISTANCE = 18.0  # metres, the best fit for those pictures
TYPICAL_FACE = (0.164, -0.049)  # a left-hand-drive driver, until a face has been seen
MAX_FRAME_AGE = 0.5  # seconds
MAX_SILENCE = 1.0  # seconds without selfdriveState
# Moving the picture on with the car suits what stands still but misplaces traffic keeping pace; by the upper speed it no longer helps.
SHIFT_FADE_SPEEDS = (22.0, 27.0)  # m/s
SHOWN_LATER = 0.035  # seconds from drawing to the middle of the picture's time on screen (estimated)
PICTURE_TAKEN = 0.008  # seconds from a camera's start of frame to the lines that matter here, matched to the gyro
PICTURE_AGE = 0.07  # seconds, on average, from the camera taking a picture to the driver seeing it
FACE_FOUND = 0.042  # seconds from the cabin camera's start of frame to driverStateV2
SMOOTH_FPS = 60  # the cameras run at 20, but the newest picture is aimed anew for every screen frame
PICTURE_SIZE = (540, 270)  # drawn small and stretched: one camera pixel still covers about 5 of these
FULL_LIGHT = 70.0  # the camera's light reading is 96-100 by day and 0 at night

SHADER = """
  #version 300 es
  #extension GL_OES_EGL_image_external_essl3 : enable
  precision highp float;
  in vec2 fragTexCoord;
  uniform samplerExternalOES texture0;
  uniform vec3 row0;
  uniform vec3 row1;
  uniform vec3 row2;
  uniform vec2 frame_size;
  uniform float focal;
  uniform float light;
  out vec4 fragColor;
  // One camera pixel covers about 18 screen pixels, so blend with a cubic B-spline (four linear reads).
  vec3 smooth_sample(vec2 pixel) {
    pixel -= 0.5;
    vec2 f = fract(pixel);
    pixel -= f;
    vec2 w0 = (1.0 - f) * (1.0 - f) * (1.0 - f) / 6.0;
    vec2 w1 = (4.0 - 6.0 * f * f + 3.0 * f * f * f) / 6.0;
    vec2 w3 = f * f * f / 6.0;
    vec2 near = w0 + w1;
    vec2 a = (pixel - 0.5 + w1 / near) / frame_size;
    vec2 b = (pixel + 1.5 + w3 / (1.0 - near)) / frame_size;
    vec3 top = mix(texture(texture0, vec2(b.x, a.y)).rgb, texture(texture0, a).rgb, near.x);
    vec3 bottom = mix(texture(texture0, b).rgb, texture(texture0, vec2(a.x, b.y)).rgb, near.x);
    return mix(bottom, top, near.y);
  }
  // The wide camera shows grey road slightly green (on every drive checked), and the screen is far dimmer than daylight.
  vec3 like_outside(vec3 rgb) {
    float brightness = dot(rgb, vec3(0.299, 0.587, 0.114));
    rgb = clamp(rgb + min(brightness / 0.2, 1.0) * vec3(0.0375, -0.019, 0.0), 0.0, 1.0);
    rgb = pow(rgb, vec3(2.2));
    rgb *= 3.0 / (1.0 + 2.0 * max(rgb.r, max(rgb.g, rgb.b)));  // up to 3 times brighter without clipping or changing the hue
    return pow(rgb, vec3(1.0 / 2.2));
  }
  void main() {
    vec3 screen = vec3(fragTexCoord, 1.0);
    vec3 ray = vec3(dot(row0, screen), dot(row1, screen), dot(row2, screen));
    float off_axis = max(length(ray.xy), 1e-6);
    vec2 pixel = 0.5 * frame_size + focal * atan(off_axis, ray.z) / off_axis * ray.xy;
    fragColor = vec4(light * like_outside(smooth_sample(pixel)), 1.0);
  }
  """


UNIFORM_TYPES = {
  **dict.fromkeys(("row0", "row1", "row2"), rl.ShaderUniformDataType.SHADER_UNIFORM_VEC3),
  "frame_size": rl.ShaderUniformDataType.SHADER_UNIFORM_VEC2,
  **dict.fromkeys(("focal", "light"), rl.ShaderUniformDataType.SHADER_UNIFORM_FLOAT),
}


def eye_position(face, distance: float, eye: int) -> np.ndarray:
  """Where the driver's eye is, from driver monitoring's facePosition and the eyes-to-screen distance."""
  x, y = FACE_SCALE * face
  ray = np.array([-1.0, -x, y])  # the cabin camera looks backwards: its right is the car's left
  offset = CABIN_LENS + [0.0, eye * HALF_EYE_SPACING, -EYES_ABOVE_FACE]
  return offset + distance * ray / np.linalg.norm(ray)


def lines_of_sight(eye: np.ndarray, shift, wide_from_device_euler, road_euler, travel: float = 0.0, turned=(0.0, 0.0, 0.0)) -> np.ndarray:
  """The shader's rows: what the eye sees through each spot of the screen, as seen by the wide camera.

  The camera's picture is from before the car went `travel` metres and `turned` (radians: rolled right, nose up, to the right).
  """
  (width, height), (right, down) = SCREEN_SIZE, np.asarray(shift) / 1000
  ray_from_screen = np.array([[0.0, 0.0, 0.0], [width, 0.0, -width / 2 - right], [0.0, height, -height / 2 - down]])
  ray_from_screen[:, 2] -= eye
  forward = rot_from_euler(road_euler)[:, 0]
  closeness = forward @ ray_from_screen / SCENE_DISTANCE  # 1 / how many rays it takes to get there
  camera_from_device = view_frame_from_device_frame @ rot_from_euler(wide_from_device_euler)
  camera_from_now = camera_from_device @ rot_from_euler(turned)
  start = camera_from_now @ (eye + forward * travel) - camera_from_device @ WIDE_LENS
  return camera_from_now @ ray_from_screen + np.outer(start, closeness)


@cache
def saved_calibration():
  """The last drive's camera alignment, for use before calibration has been heard on this one."""
  saved = get_cache(ui_state.params, "CalibrationParams")
  return messaging.log_from_bytes(saved, log.Event).extrinsicsCalibration if saved else None


def camera_alignment() -> tuple[list[float], list[float]]:
  calibration = ui_state.sm["extrinsicsCalibration"]
  if len(calibration.wideFromDeviceEuler) != 3:
    calibration = saved_calibration()
  if calibration is None or len(calibration.wideFromDeviceEuler) != 3 or len(calibration.rpyCalib) != 3:
    return [0.0] * 3, [0.0] * 3
  return list(calibration.wideFromDeviceEuler), list(calibration.rpyCalib)


class WideWindow(CameraView):
  FRAGMENT_SHADER = SHADER

  def __init__(self):
    super().__init__("camerad", VisionStreamType.VISION_STREAM_WIDE_ROAD)
    self.uniforms: dict[str, np.ndarray] = {}

  def _init_clients(self, name, stream_type):
    self._clients = {stream_type: VisionIpcClient(name, stream_type, conflate=True)}
    self.client = self._clients[stream_type]

  def _init_color_uniforms(self, stream_type):
    self._locations = {name: rl.get_shader_location(self.shader, name) for name in UNIFORM_TYPES}

  def _update_texture_color_filtering(self):
    for name, value in self.uniforms.items():
      rl.set_shader_value(self.shader, self._locations[name], np.asarray(value, dtype=np.float32), UNIFORM_TYPES[name])


class Turning:
  """How far the device has turned (rolled right, nose up, to the right), from its gyro."""

  def __init__(self):
    self._times: deque[float] = deque(maxlen=64)  # 0.6 s
    self._angles: deque[np.ndarray] = deque(maxlen=64)
    self._offset: np.ndarray | None = None  # what the gyro reads at rest

  def add(self, seconds: float, reading) -> None:
    rate = -np.asarray(reading, dtype=float)[::-1]  # as in locationd
    step = min(seconds - self._times[-1], 0.1) if self._times else 0.0
    self._angles.append((self._angles[-1] if self._angles else np.zeros(3)) + rate * step)
    self._times.append(seconds)

  def correct(self, seconds: float, true_rate) -> None:
    """Learn the gyro's offset from locationd, which has already taken it out."""
    if len(self._times) > 8 and self._times[0] < seconds - 0.05:
      offset = self._raw(seconds - 0.05, seconds) / 0.05 - true_rate
      self._offset = offset if self._offset is None else self._offset + 0.02 * (offset - self._offset)

  def _raw(self, start: float, end: float) -> np.ndarray:
    angles = np.array(self._angles)
    return np.array([np.interp(end, self._times, axis) - np.interp(start, self._times, axis) for axis in angles.T])

  def between(self, start: float, end: float) -> np.ndarray:
    """Radians turned; the end may be a little ahead of the last reading, which is taken to carry on."""
    if len(self._times) < 8 or not self._times[0] <= start or end - self._times[-1] > 0.15:
      return np.zeros(3)
    last = self._times[-1]
    turned = self._raw(start, end) + self._raw(self._times[-5], last) / (last - self._times[-5]) * max(end - last, 0.0)
    return turned - (0.0 if self._offset is None else self._offset * (end - start))


class Head:
  """Where the driver's face will be, in facePosition units: tracks place and speed, and looks ahead only when it really moves."""

  def __init__(self):
    self._place = self.shown = np.array(TYPICAL_FACE)
    self._speed = np.zeros(2)
    self._seen = self._drawn = -np.inf

  def add(self, seconds: float, face) -> None:
    face, step = np.array(face), seconds - self._seen
    if step > 0.3:
      self._place, self._speed = face, np.zeros(2)
    elif step > 0:
      expected = self._place + self._speed * step
      self._place = expected + 0.86 * (face - expected)
      self._speed = self._speed + 0.72 * (face - expected) / 0.05  # tuned together on recorded heads, at 20 per second
    self._seen = seconds

  def at(self, seconds: float) -> np.ndarray:
    ahead = seconds - self._seen
    if ahead > 0.3:  # hidden: assumed to be where it was
      target = self._place
    else:
      square = self._speed @ self._speed
      target = self._place + self._speed * square / (square + 0.04 ** 2) * (0.8 * ahead + EASE)  # 0.04 is about 6 cm/s
    step = min(seconds - self._drawn, 1.0)
    self.shown = self.shown + (target - self.shown) * step / (EASE + step)
    self._drawn = seconds
    return self.shown


class SeeThrough:
  """What a sleeping screen shows. The screen still counts as asleep, so waking it works as it always has."""

  def __init__(self):
    self._settings = DEFAULTS
    self._settings_time = -np.inf
    self._window: WideWindow | None = None
    self._frame_id = -1
    self._frame_time = -np.inf
    self._small: rl.RenderTexture | None = None
    self._gyro = None
    self._sm: messaging.SubMaster | None = None
    self._turning = Turning()
    self._head = Head()
    self.face_seen = False
    self._failed = False
    self._cycles = 0

  def use(self, settings: dict) -> None:
    self._settings = settings
    self._settings_time = time.monotonic()

  def ready(self) -> bool:
    """Whether a sleeping screen has a live picture to show; it goes dark otherwise."""
    if time.monotonic() - self._settings_time > 1.0:
      self.use(read_settings(ui_state.params))
    # selfdrived's silence is an emergency that only the awake screen can show; never cover it with a calm road.
    talking = time.monotonic() - ui_state.sm.recv_time["selfdriveState"] < MAX_SILENCE
    return self._settings["enabled"] and talking and self.poll()

  def poll(self) -> bool:
    if self._failed:
      return False
    try:
      if self._window is None:
        self._window = WideWindow()
      window = self._window
      if not window._use_egl or not window._poll_camera():
        return False
      if window.client.frame_id != self._frame_id:
        self._frame_id = window.client.frame_id
        self._frame_time = time.monotonic()
      return time.monotonic() - self._frame_time < MAX_FRAME_AGE
    except Exception:
      self._fail()
      return False

  def prepare(self, light: float = 1.0) -> bool:
    """Draw the newest picture off-screen, ready for draw(). False when there is none.

    Only between frames: on the comma a frame is itself drawn off-screen, and ending this drawing would cut that one off (all black).
    """
    if not self.poll():
      return False
    try:
      window = self._window
      frame = window.frame
      if self._small is None:
        self._small = rl.load_render_texture(*PICTURE_SIZE)
        rl.set_texture_filter(self._small.texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
        rl.set_texture_wrap(self._small.texture, rl.TextureWrap.TEXTURE_WRAP_CLAMP)
      self._listen()
      shown = time.clock_gettime(time.CLOCK_BOOTTIME) + SHOWN_LATER
      eye = eye_position(self._head.at(shown), self._settings["distance"] / 100, self._settings["eye"])
      motion = self._motion(window.client.timestamp_sof / 1e9 + PICTURE_TAKEN, shown)
      rows = lines_of_sight(eye, self._settings["shift"], *camera_alignment(), *motion)
      window.uniforms = {"row0": rows[0], "row1": rows[1], "row2": rows[2],
                         "frame_size": (frame.width, frame.height), "focal": [WIDE_FOCAL], "light": [light]}
      width, height = PICTURE_SIZE
      rl.begin_texture_mode(self._small)
      try:
        window._render_egl(rl.Rectangle(0, 0, frame.width, frame.height), rl.Rectangle(0, 0, width, height))
      finally:
        rl.end_texture_mode()  # or the whole UI would keep drawing in here, unseen
      return True
    except Exception:
      self._fail()
      return False

  def draw(self, rect: rl.Rectangle) -> None:
    """Show the picture that prepare() has just drawn."""
    width, height = PICTURE_SIZE
    rl.draw_texture_pro(self._small.texture, rl.Rectangle(0, 0, width, -height), rect, rl.Vector2(0, 0), 0.0, rl.WHITE)

  def draw_asleep(self, width: int, height: int) -> bool:
    """One UI cycle of a sleeping screen, in several smooth frames. False when it is dark and nothing was drawn."""
    if not device.sleep_lit:
      return False
    began, frames = time.monotonic(), max(SMOOTH_FPS // gui_app.target_fps, 1)
    rl.set_target_fps(SMOOTH_FPS)
    for _ in range(frames):
      # At night the camera brightens the road and the backlight stops at 30%, so fade the picture out instead.
      live = self.prepare(min(max(ui_state.light_sensor, 0.0) / FULL_LIGHT, 1.0))
      rl.begin_drawing()
      rl.clear_background(rl.BLACK)
      if live:
        self.draw(rl.Rectangle(0, 0, width, height))
      rl.end_drawing()
    rl.set_target_fps(gui_app.target_fps)
    self._cycles += 1
    if self._cycles % 600 == 0:  # about every 30 s; uiDebug says nothing while the screen is asleep
      cloudlog.debug(f"see-through drew {frames} frames in {1000 * (time.monotonic() - began):.0f} ms")
    return True

  def _fail(self) -> None:
    # This runs on the driving UI's own thread: go dark for good rather than take the UI down.
    cloudlog.exception("see-through screen failed")
    self._failed = True

  def _motion(self, taken: float, shown: float) -> tuple[float, np.ndarray]:
    """How far to move the picture on, and how far the car turned, between the camera taking it and the driver seeing it.

    Turning moves everything alike, so it follows every screen frame. Travel does not, and SCENE_DISTANCE is only a guess: following it
    slid cars alongside, far scenery and drops on the windshield 13 mm sideways at 35 mph and snapped them back with each new picture.
    """
    sm = ui_state.sm
    speed = sm["carState"].vEgo if sm.alive["carState"] else 0.0
    return speed * PICTURE_AGE * np.interp(speed, SHIFT_FADE_SPEEDS, (1.0, 0.0)), self._turning.between(taken, shown)

  def _listen(self) -> None:
    if self._sm is None:  # ui_state's is only read 20 times a second
      self._gyro, self._sm = messaging.sub_sock("gyroscope"), messaging.SubMaster(["driverStateV2", "deviceMotion"])
    for data in messaging.drain_sock_raw(self._gyro)[-64:]:
      reading = messaging.log_from_bytes(data, log.Event).gyroscope
      if reading.which() == "gyroUncalibrated":
        self._turning.add(reading.timestamp / 1e9, reading.gyroUncalibrated.v)
    sm = self._sm
    sm.update(0)
    if sm.updated["deviceMotion"] and sm["deviceMotion"].angularVelocityDevice.valid:
      rate = sm["deviceMotion"].angularVelocityDevice
      self._turning.correct(sm.logMonoTime["deviceMotion"] / 1e9 - 0.01, np.array([rate.x, rate.y, rate.z]))
    if sm.updated["driverStateV2"]:
      state = sm["driverStateV2"]
      face = state.rightDriverData if ui_state.sm["driverMonitoringState"].isRHD else state.leftDriverData
      self.face_seen = face.faceProb > 0.7 and max(face.facePositionStd, default=1.0) < 0.01
      if self.face_seen:
        self._head.add(sm.logMonoTime["driverStateV2"] / 1e9 - FACE_FOUND + PICTURE_TAKEN, face.facePosition)
    elif not sm.alive["driverStateV2"]:
      self.face_seen = False


see_through = SeeThrough()


BAR_HEIGHT = 190


class SeeThroughSetup(Widget):
  """Parked page: the live see-through picture with its settings on top."""

  def __init__(self):
    super().__init__()
    self._settings, self._read_time = dict(DEFAULTS), 0.0
    self._switch = self._child(Button("", self._toggle, font_size=50))
    self._eye = self._child(Button(lambda: tr(EYES[self._settings["eye"]]), self._next_eye, font_size=50))
    self._closer = self._child(Button("-", lambda: self._move(-1)))
    self._farther = self._child(Button("+", lambda: self._move(1)))
    self._recenter = self._child(Button(lambda: tr("Re-center"), lambda: self._save(shift=DEFAULTS["shift"]), font_size=50))
    self._drag_from: MousePos | None = None
    self._live = False
    self._done = self._child(Button(lambda: tr("Done"), gui_app.pop_widget, button_style=ButtonStyle.PRIMARY))
    device.add_interactive_timeout_callback(self._close)

  def show_event(self):
    super().show_event()
    self._read()
    gui_app.add_render_prepare(self._prepare, self.hide_event)
    device.set_override_interactive_timeout(300)
    live_params(ui_state.params).put_bool("IsDriverViewEnabled", True, block=True)  # runs the cameras while parked

  def hide_event(self):
    super().hide_event()
    gui_app.remove_render_prepare(self._prepare)
    device.set_override_interactive_timeout(None)
    live_params(ui_state.params).put_bool("IsDriverViewEnabled", False, block=True)

  def _close(self):
    if gui_app.get_active_widget() is self:
      gui_app.pop_widget()

  def _read(self):
    self._settings, self._read_time = read_settings(ui_state.params), time.monotonic()

  def _save(self, **changes):
    self._settings, self._read_time = {**self._settings, **changes}, time.monotonic()
    live_params(ui_state.params).put(PARAM, self._settings)

  def _toggle(self):
    self._save(enabled=not self._settings["enabled"])

  def _next_eye(self):
    self._save(eye=(self._settings["eye"] + 2) % 3 - 1)

  def _move(self, step: int):
    self._save(distance=int(np.clip(self._settings["distance"] + step, *DISTANCE_LIMITS)))

  def _handle_mouse_event(self, mouse_event: MouseEvent) -> None:
    """Dragging moves the picture with the finger."""
    pos = mouse_event.pos
    if mouse_event.left_pressed:
      self._drag_from = pos if pos.y < self._rect.y + self._rect.height - BAR_HEIGHT else None
    elif self._drag_from is not None:
      mm = 1000 * SCREEN_SIZE[0] / self._rect.width
      right, down = self._settings["shift"]
      moved = np.clip([right + mm * (pos.x - self._drag_from.x), down + mm * (pos.y - self._drag_from.y)], -SHIFT_LIMIT, SHIFT_LIMIT)
      self._settings = {**self._settings, "shift": moved.tolist()}
      self._drag_from = pos
      if mouse_event.left_released:
        self._drag_from = None
        self._save()

  def _prepare(self) -> None:
    if self._drag_from is None and time.monotonic() - self._read_time > 0.5:
      self._read()  # Galaxy may have changed something
    see_through.use(self._settings)
    self._live = see_through.prepare()

  def _render(self, rect: rl.Rectangle):
    if ui_state.ignition:  # the cameras running for this page keep the car from going onroad
      self._close()
      return
    if self._live:
      see_through.draw(rect)
    hint = (tr("camera starting") if not self._live else tr("Looking for your face") if not see_through.face_seen else
            tr("Choose one eye, close the other, and drag the picture into line. Too small: tap +. Too big: tap -."))
    self._band(rl.Rectangle(rect.x, rect.y, rect.width, 110))
    gui_label(rl.Rectangle(rect.x, rect.y, rect.width, 110), hint, font_size=42, alignment=TextAlignment.CENTER)

    bar = rl.Rectangle(rect.x, rect.y + rect.height - BAR_HEIGHT, rect.width, BAR_HEIGHT)
    self._band(bar)
    self._switch.set_text(tr("See-Through: On") if self._settings["enabled"] else tr("See-Through: Off"))
    x, y = bar.x + 40, bar.y + 30
    for button, width in ((self._switch, 480), (self._eye, 330), (self._closer, 120), (None, 240), (self._farther, 120),
                          (self._recenter, 310), (self._done, 260)):
      cell = rl.Rectangle(x, y, width, 130)
      if button is None:
        gui_label(cell, f"{self._settings['distance']} cm", font_size=60, font_weight=FontWeight.BOLD, alignment=TextAlignment.CENTER)
      else:
        button.render(cell)
      x += width + 36

  @staticmethod
  def _band(rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, rl.Color(0, 0, 0, 170))


@cache
def _setup_page() -> SeeThroughSetup:
  return SeeThroughSetup()


def open_setup() -> None:
  if supported() and ui_state.is_offroad():
    gui_app.push_widget(_setup_page())


def with_settings_row(rows: tuple[FeatureRow, ...]) -> tuple[FeatureRow, ...]:
  """Custom Display Settings on the comma itself, with See-Through Screen under the screen-off settings it builds on."""
  if not supported():
    return rows
  offroad = ui_state.is_offroad()  # the page's own "parked" only means that settings are open
  row = FeatureRow(PARAM, "See-Through Screen", "On" if read_settings(ui_state.params)["enabled"] else "Off", page=PARAM, available=offroad,
                   reason="Shows the road behind the screen while it is off" if offroad else "Turn the car off to set this up")
  after = next((i for i, other in enumerate(rows, 1) if other.key == SCREEN_OFF_MINUTES), len(rows))
  return rows[:after] + (row,) + rows[after:]
