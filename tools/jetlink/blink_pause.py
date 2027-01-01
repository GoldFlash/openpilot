"""Cruise Pause and automatic indicators (fork, review of 12-31 drives).

The cruise Pause (cancel) button latches carState.cruiseCancelState until SET/RES/+/-.
Before, that latch also paused every automatic indicator for the rest of the drive
(one press at the start of a trip left the whole trip without turn signals).
Now a press pauses automatic indicators only when an indicator is lit at that moment
(the driver is cancelling that signal), and only for the guidance it was pressed on:
the next navigation instruction (new turn text or turn type) resumes them, while
cruise itself stays off. A press with no lamp lit only turns cruise off. Pressing
Pause again decides again. Physical lever and Bluetooth taps are untouched, as before.
"""

HIGHWAY_FALLBACK_LIMIT_KPH = 80.


class PauseGate:
  def __init__(self):
    self.latched = False
    self.active = False
    self.guidance = None

  def update(self, cancel_state, pressed, guidance, lamp_on=True):
    # lamp_on: a lamp is lit or this source holds an indicator right now.
    if not cancel_state:
      self.latched, self.active, self.guidance = False, False, None
    elif pressed or not self.latched:
      # A fresh press, or the latch seen for the first time (its press may fall
      # between two samples of this 20 Hz loop).
      self.latched, self.active, self.guidance = True, bool(lamp_on), guidance
    elif self.active and guidance != self.guidance:
      self.active = False
    return self.active


def guidance_of(carrot_man):
  try:
    return (str(carrot_man.szTBTMainText), int(carrot_man.xTurnInfo))
  except (AttributeError, TypeError, ValueError):
    return None


def carrot_man_of(sm):
  try:
    return sm["carrotMan"]
  except (KeyError, TypeError):
    return None


def cancel_pressed(events):
  return any(str(e.type) == "cancel" and e.pressed for e in events)


HIGHWAY_FALLBACK_MIN_KPH = 50.


class HighwayFallback:
  """Lane-change window for the ATC right-turn lane change.

  Only when the navigation app sends no road category (navi_motorway is None) and the car
  does not say motorway: a road whose speed limit is 80 km/h (50 mph) or more counts as a
  highway once the car has driven 50 km/h or faster on it, so the long window
  (AutoTurnControlRightLaneChange) applies there too. It stays a highway through traffic
  jams while the limit stays 80 or more, and ends when the limit drops. The speed
  condition keeps a stale app limit (left over after an exit) from widening the window on
  slow local streets. An explicit category from the app always wins.
  """
  def __init__(self):
    self.on = False

  def update(self, navi_motorway, car_motorway, road_limit_kph, v_ego):
    try:
      fast_road = float(road_limit_kph) >= HIGHWAY_FALLBACK_LIMIT_KPH
    except (TypeError, ValueError):
      fast_road = False
    if not fast_road:
      self.on = False
    elif float(v_ego) * 3.6 >= HIGHWAY_FALLBACK_MIN_KPH:
      self.on = True
    if navi_motorway is not None:
      return bool(navi_motorway)
    return bool(car_motorway) or self.on
