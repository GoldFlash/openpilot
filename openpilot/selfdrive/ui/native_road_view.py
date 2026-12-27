"""네이티브 모드에서 기존 AugmentedRoadView 자리를 채운다. 도로는 네이티브가 그리고,
C4 지브리 화면보호기가 표시 중일 때만 raylib이 이 위젯으로 화면보호기를 그린다."""
import math
import time

import pyray as rl

from openpilot.cereal import log
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, MouseEvent, MousePos, TextAlignment, TextAlignmentVertical, gui_app
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import gui_text_box


class NativeRoadView(Widget):
  current: 'NativeRoadView | None' = None

  def __init__(self, bookmark_callback=None):
    super().__init__()
    NativeRoadView.current = self
    self.bookmark_callback = bookmark_callback
    self._shown = False
    self._position = ''
    self._last_x: float | None = None
    self._settled = False  # C4 의 좌우 스크롤이 이 화면에서 멈춰 있다
    self._forest_saver = None  # 켜졌을 때만 만든다. 그림 변환 스레드를 평소에는 돌리지 않는다
    self._saver_failed = False
    self._saver_next_update = 0.0
    self._saver_tap_until = 0.0

  def showing(self) -> bool:
    return self._shown if gui_app.big_ui() else self._settled

  def show_event(self) -> None:
    super().show_event()
    self._shown = True

  def hide_event(self) -> None:
    super().hide_event()
    self._shown = False

  def _ensure_saver(self):
    if gui_app.big_ui() or self._saver_failed or not ui_state.onroad_mochi:
      return self._forest_saver
    if self._forest_saver is None:
      try:
        from openpilot.selfdrive.ui.mici.onroad.forest_image_saver import ForestImageSaver
        self._forest_saver = ForestImageSaver()
      except Exception as e:
        self._disable_saver(e)
    return self._forest_saver

  def _disable_saver(self, error: Exception) -> None:
    # 화면보호기 오류로 네이티브 주행 화면까지 잃지 않는다. 이번 UI 실행 동안만 끈다.
    self._saver_failed = True
    self._forest_saver = None
    print(f'native road view: Ghibli screensaver disabled after error: {error!r}')

  def _update_saver(self) -> None:
    saver = self._ensure_saver()
    if saver is None:
      return
    now = time.monotonic()
    if now < self._saver_next_update:
      return
    self._saver_next_update = now + 0.05  # 네이티브 호스트의 20Hz 판정과 맞춘다
    try:
      saver.update()
    except Exception as e:
      self._disable_saver(e)

  def saver_active(self) -> bool:
    """네이티브 호스트가 화면을 양보해야 하는지. 판정 과정에서 장면 상태도 갱신한다."""
    self._update_saver()
    saver = self._forest_saver
    return bool(saver is not None and saver.enabled and ui_state.started and saver.active)

  def set_cluster_hud_connected(self, connected: bool, show_camera: bool = False) -> None:
    pass  # 네이티브가 ClusterHudConnected 를 직접 읽는다

  def is_swiping_left(self) -> bool:
    return False

  def save_position(self) -> None:
    """장착 각도를 Carrot Web 이 읽는 DevicePosition 에 적는다. C3 는 설정 화면이 적고, C4 는 기존 주행 화면이 적던 것이다."""
    sm = ui_state.sm
    if gui_app.big_ui() or not (sm.updated['liveCalibration'] and sm.valid['liveCalibration']):
      return
    calib = sm['liveCalibration']
    if len(calib.rpyCalib) != 3 or calib.calStatus != log.LiveCalibrationData.Status.calibrated:
      return
    pitch, yaw = math.degrees(calib.rpyCalib[1]), math.degrees(calib.rpyCalib[2])
    position = f"{abs(pitch):.1f}° {'v' if pitch > 0 else '^'} {abs(yaw):.1f}° {'<' if yaw > 0 else '>'}"
    if position != self._position:
      ui_state.params.put('DevicePosition', position)
      self._position = position

  def tap(self) -> None:
    """네이티브가 받은 탭. C3 의 사이드바는 네이티브가 그리므로 C4 만 홈으로 간다."""
    if gui_app.big_ui():
      return
    self._last_x = None
    self._settled = False  # 스크롤이 끝날 때까지 네이티브로 돌아가지 않는다
    if self._click_callback:
      self._click_callback()

  def _handle_mouse_event(self, mouse_event: MouseEvent) -> None:
    saver = self._ensure_saver()
    if saver is None:
      return
    if saver.active and mouse_event.left_pressed:
      # 이 터치는 화면보호기를 잠깐 숨기는 용도다. 손을 뗄 때 홈으로 가지 않는다.
      self._saver_tap_until = time.monotonic() + 1.0
    try:
      saver.handle_mouse_event(mouse_event)
    except Exception as e:
      self._disable_saver(e)

  def _handle_mouse_release(self, mouse_pos: MousePos) -> None:
    if time.monotonic() < self._saver_tap_until:
      self._saver_tap_until = 0.0
      return
    super()._handle_mouse_release(mouse_pos)

  def _render(self, rect: rl.Rectangle) -> None:
    still = self._last_x is not None and abs(rect.x - self._last_x) < 0.5
    self._settled = still and abs(rect.x) < rect.width / 2 and not gui_app.last_mouse_event.left_down
    self._last_x = rect.x
    rl.draw_rectangle_rec(rect, rl.BLACK)
    if self.saver_active():
      try:
        self._forest_saver.render(rect)
      except Exception as e:
        self._disable_saver(e)
      else:
        return
    if not ui_state.started:
      gui_text_box(rect, self._offroad_text(), 54, alignment=TextAlignment.CENTER,
                   alignment_vertical=TextAlignmentVertical.MIDDLE, font_weight=FontWeight.DISPLAY)

  @staticmethod
  def _offroad_text() -> str:
    if ui_state.panda_type == log.PandaState.PandaType.unknown:
      return 'system booting'
    if ui_state.ignition:
      return "openpilot can't start\ncheck alerts"
    return 'start the car to\nuse openpilot'
