"""Smooth road speed-limit cap: no step brake on a lower limit, no surge when limit data drops out.

The cap (km/h) follows the posted limit (+offset) at comfortable rates:
- lower limit: falls at DOWN_MPS2 from the current cap,
- higher limit: rises at UP_MPS2 from the current speed,
- limit data lost: holds the last cap for LOST_HOLD_S, then rises at LOST_UP_MPS2
  until it no longer limits anything (the cruise set speed stays the ceiling).
- limit data back while driving faster than it: falls from the current speed, not a step.
- while cruise is off the cap follows the driver's speed, so engaging at any time starts
  from the current speed and slows gently instead of braking to the limit.
"""

NO_LIMIT_KPH = 200.0
DOWN_MPS2 = 0.7
UP_MPS2 = 0.5
LOST_UP_MPS2 = 0.3
LOST_HOLD_S = 60.0
MAX_DT_S = 1.0
STALE_S = 5.0


class RoadLimitSmoother:
  def __init__(self):
    self.cap: float | None = None
    self.t: float | None = None
    self.lost_since: float | None = None

  def reset(self) -> None:
    self.cap = self.t = self.lost_since = None

  def update(self, now: float, target_kph: float | None, v_ego_kph: float, engaged: bool = True) -> float:
    """target_kph: limit+offset in km/h, or None when there is no usable limit."""
    if self.t is not None and not 0 <= now - self.t <= STALE_S:
      self.reset()
    dt = 0.0 if self.t is None else min(now - self.t, MAX_DT_S)
    self.t = now
    v_ego_kph = max(0.0, v_ego_kph)
    if not engaged and self.cap is not None:
      self.cap = max(self.cap, v_ego_kph)

    if target_kph is None or target_kph >= NO_LIMIT_KPH:
      if self.cap is None:
        return NO_LIMIT_KPH
      if self.lost_since is None:
        self.lost_since = now
      if now - self.lost_since >= LOST_HOLD_S:
        self.cap += LOST_UP_MPS2 * 3.6 * dt
        if self.cap >= NO_LIMIT_KPH:
          self.reset()
          return NO_LIMIT_KPH
      return self.cap

    self.lost_since = None
    if self.cap is None or not engaged:
      self.cap = max(target_kph, v_ego_kph)
      return self.cap
    if target_kph < self.cap:
      self.cap = max(target_kph, self.cap - DOWN_MPS2 * 3.6 * dt)
    elif target_kph > self.cap:
      self.cap = min(target_kph, max(self.cap, v_ego_kph) + UP_MPS2 * 3.6 * dt)
    return self.cap
