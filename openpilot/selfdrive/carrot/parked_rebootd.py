#!/usr/bin/env python3
"""Restart the device to apply a downloaded update once the car has been parked.

Carrot Web pulls updates into /data/openpilot but, with its own restart setting
"off", they only take effect at the next device restart. This daemon restarts
when all of these hold:
  - the checkout HEAD differs from the HEAD this boot started with,
    and that new HEAD has been stable for a while (no update in progress),
  - the car has been off (offroad) continuously for N minutes,
  - the device has been up for at least 10 minutes,
  - no git operation is running.

The time the car was switched off survives the restart, so an update that lands
while the car is still parked is applied without waiting another N minutes.

Config: /data/media/0/carrot/auto_reboot_parked.json  {"minutes": 30}  (0 = off)
It works independently of Carrot Web, whose screen keeps showing its own setting.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/data/openpilot")
CONFIG = Path("/data/media/0/carrot/auto_reboot_parked.json")
PARKED_STATE = Path("/data/media/0/carrot/parked_since.json")
BOOT_HEAD = Path("/dev/shm/carrot_parked_reboot_boot_head")  # tmpfs: cleared by every restart
LOOP_S = 30
MIN_UPTIME_S = 600
HEAD_STABLE_S = 120
PARKED_MAX_AGE_S = 7 * 24 * 3600


def log(msg: str) -> None:
  print(f"parked_rebootd: {msg}", file=sys.stderr, flush=True)


def parked_minutes(path: Path = CONFIG) -> int:
  try:
    minutes = int(json.loads(path.read_text(encoding="utf-8")).get("minutes", 0))
  except Exception:
    return 0
  return minutes if 0 < minutes <= 24 * 60 else 0


def uptime() -> float:
  try:
    return float(Path("/proc/uptime").read_text().split()[0])
  except Exception:
    return 0.0


def git_head(repo: Path = REPO) -> str | None:
  try:
    out = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20)
  except Exception:
    return None
  head = out.stdout.strip()
  return head if out.returncode == 0 and len(head) == 40 else None


def git_busy(repo: Path = REPO) -> bool:
  return (repo / ".git" / "index.lock").exists()


class ParkedTracker:
  """Remembers when the car was switched off, across device restarts."""

  def __init__(self, path: Path = PARKED_STATE, clock=time.time) -> None:
    self.path = path
    self.clock = clock

  def _read(self) -> float | None:
    try:
      return float(json.loads(self.path.read_text(encoding="utf-8"))["since"])
    except Exception:
      return None

  def update(self, offroad: bool | None) -> float | None:
    """Seconds parked so far, or None while driving or unknown."""
    if offroad is None:
      return None
    if not offroad:
      try:
        self.path.unlink()
      except OSError:
        pass
      return None
    now = self.clock()
    since = self._read()
    if since is None or since > now or now - since > PARKED_MAX_AGE_S:
      since = now
      try:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"since": since}), encoding="utf-8")
        tmp.replace(self.path)
      except OSError:
        return None
    return now - since


class PendingUpdate:
  """True once HEAD moved away from the boot HEAD and stayed put for a while."""

  def __init__(self, boot_head: str, clock=time.monotonic) -> None:
    self.boot_head = boot_head
    self.clock = clock
    self.seen: str | None = None
    self.seen_at = 0.0

  def update(self, head: str | None) -> bool:
    if head is None or head == self.boot_head:
      self.seen = None
      return False
    now = self.clock()
    if head != self.seen:
      self.seen, self.seen_at = head, now
    return now - self.seen_at >= HEAD_STABLE_S


def should_reboot(minutes: int, parked_s: float | None, pending: bool, up_s: float, busy: bool) -> bool:
  return (minutes > 0 and pending and not busy and up_s >= MIN_UPTIME_S and
          parked_s is not None and parked_s >= minutes * 60)


def load_boot_head(path: Path = BOOT_HEAD) -> str | None:
  try:
    head = path.read_text().strip()
    if len(head) == 40:
      return head
  except OSError:
    pass
  head = git_head()
  if head:
    try:
      path.write_text(head)
    except OSError:
      pass
  return head


def offroad_state(params) -> bool | None:
  try:
    onroad = params.get_bool("IsOnroad")
    offroad = params.get_bool("IsOffroad")
  except Exception:
    return None
  if onroad == offroad:
    return None
  return offroad


def main() -> None:
  from openpilot.common.params import Params
  from openpilot.system.hardware import HARDWARE

  os.nice(10)
  params = Params()
  boot_head = None
  while boot_head is None:
    boot_head = load_boot_head()
    if boot_head is None:
      time.sleep(LOOP_S)
  log(f"boot head {boot_head[:9]}")
  tracker = ParkedTracker()
  pending = PendingUpdate(boot_head)
  announced = False
  while True:
    minutes = parked_minutes()
    parked_s = tracker.update(offroad_state(params))
    head = git_head() if minutes > 0 else None
    is_pending = pending.update(head)
    if is_pending and not announced:
      log(f"update {head[:9]} waiting; restart after {minutes} min parked")
      announced = True
    if should_reboot(minutes, parked_s, is_pending, uptime(), git_busy()):
      log(f"restarting to apply {head[:9]} (parked {parked_s / 60:.0f} min)")
      HARDWARE.reboot()
      time.sleep(600)
    time.sleep(LOOP_S)


if __name__ == "__main__":
  main()
