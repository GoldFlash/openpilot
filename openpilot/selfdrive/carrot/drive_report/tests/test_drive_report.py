import json
import os
import subprocess
import time
from types import SimpleNamespace as NS

from openpilot.selfdrive.carrot.drive_report import reportd
from openpilot.selfdrive.carrot.drive_report.summarize import SENSITIVE_KEY, Summarizer


def cs(v=10.0, steer_pressed=False, gas=False, brake=False, left=False, right=False, angle=0.0, a=0.0):
  return NS(vEgo=v, aEgo=a, vCruise=80.0, steeringAngleDeg=angle, steeringPressed=steer_pressed,
            gasPressed=gas, brakePressed=brake, leftBlinker=left, rightBlinker=right)


def cc(lat=True, lon=True, left=False, right=False):
  return NS(latActive=lat, longActive=lon, leftBlinker=left, rightBlinker=right)


def run(frames):
  s = Summarizer()
  s.feed(0.0, "selfdriveState", NS(enabled=True, alertText1=""))
  t = 0.0
  for f in frames:
    t += 0.05
    for which, msg in f:
      s.feed(t, which, msg)
  return s.result()


def test_steer_override_episode():
  frames = [[("carControl", cc()), ("carState", cs())]] * 10
  frames += [[("carControl", cc()), ("carState", cs(steer_pressed=True, angle=30))]] * 20
  frames += [[("carControl", cc()), ("carState", cs())]] * 5
  rep = run(frames)
  ev = rep["events"]["steer_override"]
  assert len(ev) == 1 and ev[0]["dur_s"] >= 0.9 and ev[0]["steer_max_deg"] == 30


def test_short_steer_touch_ignored():
  frames = [[("carControl", cc()), ("carState", cs(steer_pressed=True))]] * 4 + [[("carControl", cc()), ("carState", cs())]] * 4
  assert run(frames)["events"]["steer_override"] == []


def test_commanded_blinker_that_never_lit():
  frames = [[("carControl", cc(left=True)), ("carState", cs())]] * 40 + [[("carControl", cc()), ("carState", cs())]] * 2
  ev = run(frames)["events"]["commanded_not_lit"]
  assert len(ev) == 1 and ev[0]["side"] == "left"


def test_lamp_on_after_turn_and_source():
  frames = [[("carControl", cc(right=True)), ("carState", cs(right=True, angle=10))]] * 10
  frames += [[("carControl", cc(right=True)), ("carState", cs(right=True, angle=90))]] * 2
  frames += [[("carControl", cc()), ("carState", cs(right=True, angle=5))]] * 100
  frames += [[("carControl", cc()), ("carState", cs())]] * 2
  rep = run(frames)
  lamp = rep["events"]["lamp"][0]
  assert lamp["by"] == "comma" and lamp["side"] == "right"
  assert 4.5 < lamp["on_after_turn_peak_s"] < 5.5
  assert rep["events"]["commanded_not_lit"] == []


def test_brake_disengage_cause():
  s = Summarizer()
  s.feed(0.0, "selfdriveState", NS(enabled=True, alertText1=""))
  s.feed(0.1, "carState", cs(brake=True))
  s.feed(0.2, "selfdriveState", NS(enabled=False, alertText1="Disengaged"))
  rep = s.result()
  assert rep["events"]["brake_override"][0]["v_mph"] > 0
  assert rep["events"]["disengage"][0]["cause"] == "brake"
  assert rep["alerts"] == {"Disengaged": 1}


def test_sensitive_keys_filtered():
  for k in ("DongleId", "GithubUsername", "MapboxToken", "LastGPSPosition", "NaviDestination", "HomeAddress"):
    assert SENSITIVE_KEY.search(k), k
  for k in ("AutoRoadSpeedLimitOffset", "ModelPathIndicator", "SteerRatio"):
    assert not SENSITIVE_KEY.search(k), k


def _touch(realdata, seg, age_s):
  os.makedirs(os.path.join(realdata, seg), exist_ok=True)
  p = os.path.join(realdata, seg, "rlog.zst")
  open(p, "w").close()
  t = time.time() - age_s
  os.utime(p, (t, t))


def test_pending_routes_bootstrap_skips_old(tmp_path):
  paths = reportd.Paths(str(tmp_path / "base"), str(tmp_path / "realdata"))
  os.makedirs(paths.base)
  _touch(paths.realdata, "00000001--aaaa--0", 3 * 86400)
  _touch(paths.realdata, "00000002--bbbb--0", 3600)
  _touch(paths.realdata, "00000002--bbbb--1", 3000)
  assert reportd.pending_routes(paths) == ["00000002--bbbb"]
  reportd.mark_done(paths, "00000002--bbbb")
  assert reportd.pending_routes(paths) == []
  _touch(paths.realdata, "00000003--cccc--0", 60)
  assert reportd.pending_routes(paths) == ["00000003--cccc"]


def test_upload_to_git_repo(tmp_path):
  remote = tmp_path / "remote.git"
  subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
  seed = tmp_path / "seed"
  subprocess.run(["git", "clone", "-q", str(remote), str(seed)], check=True)
  (seed / "README.md").write_text("x")
  ident = ["-c", "user.name=t", "-c", "user.email=t@t"]
  subprocess.run(["git", "-C", str(seed), "add", "."], check=True)
  subprocess.run(["git", "-C", str(seed), *ident, "commit", "-q", "-m", "init"], check=True)
  subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "HEAD:main"], check=True)

  paths = reportd.Paths(str(tmp_path / "base"), str(tmp_path / "realdata"))
  os.makedirs(paths.outbox)
  name = "2026-12-30_0812_00000002--bbbb.json"
  with open(os.path.join(paths.outbox, name), "w") as f:
    json.dump({"route": "00000002--bbbb"}, f)
  assert reportd.upload(paths, {"repo": str(remote)})
  assert os.listdir(paths.outbox) == []
  out = subprocess.run(["git", "-C", str(remote), "show", f"main:summaries/2026-12/{name}"], capture_output=True, text=True, check=True)
  assert json.loads(out.stdout)["route"] == "00000002--bbbb"
  # Nothing waiting is a no-op success.
  assert reportd.upload(paths, {"repo": str(remote)})
