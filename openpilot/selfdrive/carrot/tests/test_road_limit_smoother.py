from openpilot.selfdrive.carrot.road_limit_smoother import (LOST_HOLD_S, NO_LIMIT_KPH, RoadLimitSmoother)


def run(sm, t0, seconds, target, v, step=0.05):
  cap = None
  t = t0
  while t < t0 + seconds - 1e-9:
    t += step
    cap = sm.update(t, target, v)
  return t, cap


def test_no_data_ever_is_unlimited():
  sm = RoadLimitSmoother()
  assert sm.update(0.0, None, 100.0) == NO_LIMIT_KPH


def test_limit_drop_ramps_down():
  sm = RoadLimitSmoother()
  t, cap = run(sm, 0, 2, 88.0, 88.0)
  assert cap == 88.0
  t, cap = run(sm, t, 1.0, 72.0, 88.0)
  assert 85.0 < cap < 86.0  # 0.7 m/s^2 = 2.52 km/h per second
  t, cap = run(sm, t, 10, 72.0, 80.0)
  assert cap == 72.0


def test_limit_rise_ramps_up_from_current_speed():
  sm = RoadLimitSmoother()
  t, cap = run(sm, 0, 2, 56.0, 56.0)
  t, cap = run(sm, t, 1.0, 88.0, 56.0)
  assert 57.0 < cap < 59.0  # 0.5 m/s^2 = 1.8 km/h per second


def test_data_loss_holds_then_rises_slowly():
  sm = RoadLimitSmoother()
  t, cap = run(sm, 0, 2, 72.0, 72.0)
  t, cap = run(sm, t, LOST_HOLD_S - 1, None, 72.0)
  assert cap == 72.0
  t, cap = run(sm, t, 11, None, 72.0)
  assert 72.0 < cap < 72.0 + 0.3 * 3.6 * 11
  t, cap = run(sm, t, 200, None, 72.0)
  assert cap == NO_LIMIT_KPH


def test_data_back_while_fast_falls_from_speed():
  sm = RoadLimitSmoother()
  t, cap = run(sm, 0, 1, None, 110.0)
  assert cap == NO_LIMIT_KPH
  cap = sm.update(t + 0.05, 88.0, 110.0)
  assert cap > 109.0


def test_stale_resets():
  sm = RoadLimitSmoother()
  run(sm, 0, 2, 72.0, 72.0)
  assert sm.update(100.0, None, 72.0) == NO_LIMIT_KPH


def test_engaging_above_limit_slows_gently():
  sm = RoadLimitSmoother()
  t = 0.0
  for _ in range(200):  # driver drives 110 km/h in an 88 km/h zone with cruise off
    t += 0.05
    cap = sm.update(t, 88.0, 110.0, engaged=False)
  assert cap == 110.0
  cap = sm.update(t + 1.0, 88.0, 110.0, engaged=True)
  assert 107.0 < cap < 108.0


def test_engaging_in_data_gap_starts_from_speed():
  sm = RoadLimitSmoother()
  run(sm, 0, 2, 72.0, 72.0)
  cap = sm.update(2.1, None, 100.0, engaged=False)
  assert cap == 100.0
