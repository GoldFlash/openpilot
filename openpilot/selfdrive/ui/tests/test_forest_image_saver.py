import base64
import importlib.util
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

UI_DIR = Path(__file__).resolve().parents[1]
SAVER_PATH = UI_DIR / 'mici/onroad/forest_image_saver.py'


def load_saver(monkeypatch):
  class MochiSaver:
    def __init__(self):
      self.active = False
      self._dismissed = False
      self._auto_started = False

    @property
    def enabled(self):
      return True

    def handle_mouse_event(self, ev):
      if self.active and ev.left_pressed:
        self.active = False
        self._dismissed = True

    def update(self):
      pass

  modules = {
    'pyray': NS(Rectangle=object, Texture=object),
    'openpilot.cereal': NS(car=NS()),
    'openpilot.selfdrive.ui.mici.onroad.mochi_saver': NS(MochiSaver=MochiSaver),
    'openpilot.selfdrive.ui.ui_state': NS(ui_state=NS(started=True, onroad_mochi=True)),
    'openpilot.system.ui.lib.application': NS(FontWeight=None, gui_app=NS()),
    'openpilot.system.ui.lib.text_measure': NS(measure_text_cached=lambda *args: NS(x=0)),
  }
  for name, module in modules.items():
    monkeypatch.setitem(sys.modules, name, module)
  spec = importlib.util.spec_from_file_location('tested_forest_image_saver', SAVER_PATH)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  monkeypatch.setattr(module, '_log', lambda message: None)
  return module


def make_saver(module, monkeypatch):
  # __init__의 변환 스레드는 테스트에서 돌리지 않는다.
  saver = object.__new__(module.ForestImageSaver)
  saver.active = True
  saver._dismissed = False
  saver._auto_started = True
  saver._hidden_until = 0.0
  saver._hide_started_at = 0.0
  return saver


def test_touch_hide_records_start_and_end(monkeypatch):
  module = load_saver(monkeypatch)
  saver = make_saver(module, monkeypatch)
  before = time.monotonic()
  saver.handle_mouse_event(NS(left_pressed=True))
  assert not saver.active and saver._dismissed
  assert before <= saver.hide_started_at <= time.monotonic()
  assert saver.hidden_until == saver.hide_started_at + module.HIDE_S


def test_preconvert_makes_walk_assets_first(monkeypatch, tmp_path):
  module = load_saver(monkeypatch)
  saver = make_saver(module, monkeypatch)
  assets = tmp_path / 'assets'
  cache = tmp_path / 'cache'
  assets.mkdir()
  # 장면 그림은 작은 PNG를 JPG 이름으로 둔다. 변환은 PIL이 내용을 보고 읽는다.
  from PIL import Image
  import io
  buffer = io.BytesIO()
  Image.new('RGB', (8, 8)).save(buffer, format='PNG')
  encoded = base64.b64encode(buffer.getvalue())
  for name in ('scene-driving.jpg', 'scene-traffic.jpg'):
    (assets / (name + '.b64')).write_bytes(encoded)
  monkeypatch.setattr(module, '_ASSET_DIR', assets)
  monkeypatch.setattr(module, '_CACHE_DIR', cache)
  monkeypatch.setattr(module, 'SCENE_FILES', {'traffic': 'forest/scene-traffic.jpg', 'driving': 'forest/scene-driving.jpg'})
  order = []
  saver._make_walk_assets = lambda: order.append(('walk', (cache / 'scene-driving.png').exists()))
  saver._preconvert()
  assert order == [('walk', False)]  # 장면 변환보다 통통 모션 자산이 먼저다
  assert (cache / 'scene-driving.png').exists()
  assert (cache / 'scene-traffic.png').exists()
  assert not list(cache.glob('*.partial'))


def test_cache_freshness_and_atomic_write(monkeypatch, tmp_path):
  module = load_saver(monkeypatch)
  source = tmp_path / 'scene.jpg.b64'
  cache = tmp_path / 'scene.png'
  source.write_bytes(b'x')
  assert not module._fresh(cache, source)
  module._write_atomic(cache, b'png')
  assert module._fresh(cache, source)
  assert not list(tmp_path.glob('*.partial'))
  # 원본이 더 새로우면 옛 캐시를 쓰지 않는다.
  future = time.time() + 10
  os.utime(source, (future, future))
  assert not module._fresh(cache, source)


def test_cache_dir_prefers_persistent_data(monkeypatch, tmp_path):
  module = load_saver(monkeypatch)
  monkeypatch.setenv('FOREST_SAVER_CACHE_DIR', str(tmp_path / 'chosen'))
  assert module._resolve_cache_dir() == tmp_path / 'chosen'
