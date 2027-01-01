"""주행을 시작하면 화면 녹화(ScreenRecord)를 저절로 켜고, 저장공간이 바닥나면 오래된 녹화를 지운다.

- 시동 뒤 기어가 처음 D 나 R 로 바뀔 때 한 번 켠다. 시동만 걸고 P 로 있으면 켜지 않는다.
- 남은 공간이 MIN_FREE_TO_START 보다 적으면 켜지 않는다.
- 남은 공간이 TRIM_FREE_FRACTION 보다 적으면 가장 오래된 녹화부터 지운다(지금 적는 가장 새 파일은 남긴다).
  주행 로그는 deleter 가 30% 선을 지키므로, 이 선에 닿는 건 영상만 쌓였을 때뿐이다.
- 끄기: /data/media/0/carrot/auto_record.json 에 {"enabled": false}. 파일이 없으면 켠다.
"""
import json
import os
import shutil

CONFIG = "/data/media/0/carrot/auto_record.json"
FOLDER = "/data/media/0/videos"
MIN_FREE_TO_START = 15 * 1024 ** 3
TRIM_FREE_FRACTION = 0.10
TRIM_EVERY_SEC = 60.0
START_GEARS = ("drive", "reverse")


def auto_record_enabled(path: str = CONFIG) -> bool:
  try:
    with open(path) as f:
      return bool(json.load(f).get("enabled", True))
  except FileNotFoundError:
    return True
  except (OSError, ValueError, AttributeError):
    return True


def _disk(path: str):
  try:
    return shutil.disk_usage(path)
  except OSError:
    return None


def trim_videos(folder: str = FOLDER, fraction: float = TRIM_FREE_FRACTION) -> list[str]:
  """남은 공간이 fraction 보다 적은 동안 가장 오래된 mp4 를 지운다. 지운 파일 이름을 돌려준다."""
  removed: list[str] = []
  try:
    files = sorted((e for e in os.scandir(folder) if e.is_file() and e.name.endswith(".mp4")),
                   key=lambda e: e.stat().st_mtime)
  except OSError:
    return removed
  for entry in files[:-1]:  # 가장 새 파일은 녹화 중일 수 있다
    usage = _disk(folder)
    if usage is None or usage.free >= usage.total * fraction:
      break
    try:
      os.remove(entry.path)
      removed.append(entry.name)
    except OSError:
      pass
  return removed


class AutoRecord:
  def __init__(self, folder: str = FOLDER, config: str = CONFIG):
    self._folder = folder
    self._config = config
    self._armed = False
    self._last_trim = None

  def on_onroad(self) -> None:
    self._armed = auto_record_enabled(self._config)

  def on_offroad(self) -> None:
    self._armed = False

  def should_start(self, gear) -> bool:
    """시동 뒤 처음 D/R 이 되면 한 번 True. 공간이 모자라면 켜지 않고 끝낸다."""
    if not self._armed or str(gear) not in START_GEARS:
      return False
    self._armed = False
    usage = _disk(os.path.dirname(self._folder) or "/")
    if usage is not None and usage.free < MIN_FREE_TO_START:
      _log(f"auto record skipped: free {usage.free / 1024 ** 3:.1f} GB")
      return False
    return True

  def maybe_trim(self, now: float) -> list[str]:
    if self._last_trim is not None and now - self._last_trim < TRIM_EVERY_SEC:
      return []
    self._last_trim = now
    removed = trim_videos(self._folder)
    if removed:
      _log(f"auto record trimmed {len(removed)} old videos for space")
    return removed


def _log(msg: str) -> None:
  try:
    from openpilot.common.swaglog import cloudlog
    cloudlog.warning(msg)
  except Exception:
    print(msg)
