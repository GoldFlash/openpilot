#!/usr/bin/env python3
"""Summarize each finished drive after the car parks and upload the summary.

Off unless /data/media/0/carrot/drive_report/config.json exists with
{"enabled": true, "repo": "<git ssh url>", "key": "<ssh key path>"}.

- Summaries are made only while the car is off, a few minutes after parking,
  at the lowest CPU priority. Starting the car stops a summary in progress;
  it is redone after the next parking.
- Uploads (a few tens of KB) are tried whenever there is a summary waiting,
  onroad or offroad, at most every few minutes.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import sys
import time

BASE = "/data/media/0/carrot/drive_report"
REALDATA = "/data/media/0/realdata"
KNOWN_HOSTS = "/data/gitkey/known_hosts"
LOOP_S = 20
UPLOAD_RETRY_S = 300
BOOTSTRAP_AGE_S = 24 * 3600
KEEP_DONE = 400


def log(msg: str) -> None:
  print(f"drive_reportd: {msg}", file=sys.stderr, flush=True)


def load_json(path: str, default):
  try:
    with open(path) as f:
      return json.load(f)
  except Exception:
    return default


def save_json(path: str, data) -> None:
  tmp = path + ".tmp"
  with open(tmp, "w") as f:
    json.dump(data, f)
  os.replace(tmp, path)


class Paths:
  def __init__(self, base: str = BASE, realdata: str = REALDATA):
    self.base = base
    self.realdata = realdata
    self.config = os.path.join(base, "config.json")
    self.state = os.path.join(base, "state.json")
    self.outbox = os.path.join(base, "outbox")
    self.repo = os.path.join(base, "repo")


def list_routes(realdata: str) -> dict[str, float]:
  """route -> newest rlog mtime."""
  routes: dict[str, float] = {}
  for rlog in glob.glob(os.path.join(realdata, "*--*--*", "rlog.zst")):
    seg = os.path.basename(os.path.dirname(rlog))
    route = seg.rsplit("--", 1)[0]
    try:
      mt = os.path.getmtime(rlog)
    except OSError:
      continue
    routes[route] = max(routes.get(route, 0.0), mt)
  return routes


def pending_routes(paths: Paths, now: float | None = None) -> list[str]:
  """Finished routes that still need a summary, oldest first.

  Only called while offroad, so every route on disk has ended. The first run
  skips drives older than a day so an old backlog is not uploaded.
  """
  now = time.time() if now is None else now
  routes = list_routes(paths.realdata)
  state = load_json(paths.state, None)
  if state is None:
    state = {"done": sorted(r for r, mt in routes.items() if now - mt > BOOTSTRAP_AGE_S)}
    save_json(paths.state, state)
  done = set(state.get("done", []))
  return [r for r, _ in sorted(routes.items(), key=lambda kv: kv[1]) if r not in done]


def mark_done(paths: Paths, route: str) -> None:
  state = load_json(paths.state, {"done": []})
  done = [r for r in state.get("done", []) if r != route] + [route]
  state["done"] = done[-KEEP_DONE:]
  save_json(paths.state, state)


def run_summary(route: str, out_path: str, still_parked, realdata: str = REALDATA, timeout_s: int = 3600) -> bool:
  cmd = ["nice", "-n", "19", sys.executable, "-m", "openpilot.selfdrive.carrot.drive_report.summarize", route, out_path, realdata]
  proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
  start = time.monotonic()
  while proc.poll() is None:
    if not still_parked() or time.monotonic() - start > timeout_s:
      proc.kill()
      proc.wait()
      log(f"stopped summary of {route} (car started or timeout)")
      return False
    time.sleep(2)
  if proc.returncode != 0:
    err = (proc.stderr.read() or b"").decode(errors="replace")[-400:] if proc.stderr else ""
    log(f"summary of {route} failed: {err}")
  return proc.returncode == 0 and os.path.isfile(out_path)


def _git(args: list[str], cwd: str | None, env: dict, timeout: int = 90) -> subprocess.CompletedProcess:
  return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def git_env(key: str | None) -> dict:
  env = dict(os.environ)
  if key:
    env["GIT_SSH_COMMAND"] = (f"ssh -i {key} -o IdentitiesOnly=yes -o UserKnownHostsFile={KNOWN_HOSTS} "
                              "-o StrictHostKeyChecking=accept-new -o ConnectTimeout=15")
  env["GIT_TERMINAL_PROMPT"] = "0"
  return env


def upload(paths: Paths, cfg: dict) -> bool:
  files = sorted(glob.glob(os.path.join(paths.outbox, "*.json")))
  if not files:
    return True
  env = git_env(cfg.get("key"))
  branch = cfg.get("branch", "main")
  if not os.path.isdir(os.path.join(paths.repo, ".git")):
    shutil.rmtree(paths.repo, ignore_errors=True)
    r = _git(["clone", "-q", "--depth", "5", "--branch", branch, cfg["repo"], paths.repo], None, env)
    if r.returncode != 0:
      log(f"clone failed: {r.stderr.strip()[-200:]}")
      return False
  for args in (["fetch", "-q", "--depth", "5", "origin", branch], ["reset", "-q", "--hard", "FETCH_HEAD"]):
    r = _git(args, paths.repo, env)
    if r.returncode != 0:
      log(f"git {args[0]} failed: {r.stderr.strip()[-200:]}")
      return False
  for f in files:
    name = os.path.basename(f)
    month = name[:7] if name[:4].isdigit() else "unknown"
    dest = os.path.join(paths.repo, "summaries", month)
    os.makedirs(dest, exist_ok=True)
    shutil.copy2(f, os.path.join(dest, name))
  ident = ["-c", "user.name=comma", "-c", "user.email=comma@users.noreply.github.com"]
  steps = (["add", "summaries"], [*ident, "commit", "-q", "-m", f"Add {len(files)} drive summary(s)"], ["push", "-q", "origin", f"HEAD:{branch}"])
  for args in steps:
    r = _git(args, paths.repo, env)
    if r.returncode != 0 and "nothing to commit" not in (r.stdout + r.stderr):
      log(f"git {args} failed: {r.stderr.strip()[-200:]}")
      return False
  for f in files:
    os.remove(f)
  log(f"uploaded {len(files)} summary(s)")
  return True


def summary_name(route: str, out_tmp: str) -> str:
  rep = load_json(out_tmp, {})
  date = rep.get("date") or time.strftime("%Y-%m-%d")
  start = (rep.get("start") or "0000").replace(":", "")[:4]
  return f"{date}_{start}_{route}.json"


def main() -> None:
  from openpilot.common.params import Params
  params = Params()
  paths = Paths()
  offroad_since: float | None = None
  last_upload_try = 0.0
  while True:
    cfg = load_json(paths.config, {})
    if not cfg.get("enabled") or not cfg.get("repo"):
      time.sleep(60)
      continue
    os.makedirs(paths.outbox, exist_ok=True)
    offroad = params.get_bool("IsOffroad")
    now = time.monotonic()
    offroad_since = (offroad_since or now) if offroad else None
    wait_s = float(cfg.get("offroad_minutes", 3)) * 60

    if offroad_since is not None and now - offroad_since >= wait_s:
      for route in pending_routes(paths):
        tmp = os.path.join(paths.base, "working.json")
        if not run_summary(route, tmp, lambda: params.get_bool("IsOffroad")):
          if not params.get_bool("IsOffroad"):
            break
          mark_done(paths, route)  # broken route; do not retry forever
          continue
        os.replace(tmp, os.path.join(paths.outbox, summary_name(route, tmp)))
        mark_done(paths, route)
        log(f"summarized {route}")

    if glob.glob(os.path.join(paths.outbox, "*.json")) and time.monotonic() - last_upload_try >= UPLOAD_RETRY_S:
      last_upload_try = time.monotonic()
      try:
        if upload(paths, cfg):
          last_upload_try = 0.0
      except Exception as e:
        log(f"upload error: {e}")
    time.sleep(LOOP_S)


if __name__ == "__main__":
  main()
