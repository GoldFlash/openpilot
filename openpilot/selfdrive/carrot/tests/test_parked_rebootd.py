from openpilot.selfdrive.carrot import parked_rebootd as pr


class Clock:
  def __init__(self, t=1000.0):
    self.t = t

  def __call__(self):
    return self.t


def test_tracker_counts_and_resets(tmp_path):
  c = Clock()
  t = pr.ParkedTracker(tmp_path / "p.json", clock=c)
  assert t.update(True) == 0
  c.t += 1800
  assert t.update(True) == 1800
  assert t.update(None) is None
  assert t.update(False) is None
  assert t.update(True) == 0


def test_tracker_survives_restart(tmp_path):
  c = Clock()
  pr.ParkedTracker(tmp_path / "p.json", clock=c).update(True)
  c.t += 2000
  assert pr.ParkedTracker(tmp_path / "p.json", clock=c).update(True) == 2000


def test_pending_needs_new_and_stable_head():
  c = Clock()
  p = pr.PendingUpdate("a" * 40, clock=c)
  assert not p.update("a" * 40)
  assert not p.update(None)
  assert not p.update("b" * 40)
  c.t += pr.HEAD_STABLE_S - 1
  assert not p.update("b" * 40)
  c.t += 1
  assert p.update("b" * 40)
  assert not p.update("c" * 40)  # moved again: wait again


def test_should_reboot_gates():
  ok = dict(minutes=30, parked_s=1800, pending=True, up_s=600, busy=False)
  assert pr.should_reboot(**ok)
  for k, v in (("minutes", 0), ("parked_s", 1799), ("parked_s", None), ("pending", False),
               ("up_s", 599), ("busy", True)):
    assert not pr.should_reboot(**{**ok, k: v})


def test_config(tmp_path):
  f = tmp_path / "c.json"
  assert pr.parked_minutes(f) == 0
  f.write_text('{"minutes": 30}')
  assert pr.parked_minutes(f) == 30
  f.write_text('{"minutes": 99999}')
  assert pr.parked_minutes(f) == 0


def test_offroad_state():
  class P:
    def __init__(self, on, off):
      self.v = {"IsOnroad": on, "IsOffroad": off}

    def get_bool(self, k):
      return self.v[k]
  assert pr.offroad_state(P(False, True)) is True
  assert pr.offroad_state(P(True, False)) is False
  assert pr.offroad_state(P(True, True)) is None
