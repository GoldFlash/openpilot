from types import SimpleNamespace as NS
from blink_pause import PauseGate, guidance_of, cancel_pressed, HighwayFallback

A, B = ("Turn left toward Union Ave", 1), ("Turn left onto Dubois St", 1)


def test_no_pause_without_cancel_state():
  g = PauseGate()
  assert not g.update(False, False, A)


def test_pause_holds_for_same_guidance_and_resumes_on_next():
  g = PauseGate()
  assert g.update(True, True, A)
  assert g.update(True, False, A)
  assert not g.update(True, False, B)
  assert not g.update(True, False, A)  # no flapping back into pause


def test_missed_press_still_pauses_on_latch_edge():
  g = PauseGate()
  assert g.update(True, False, A)


def test_second_press_pauses_again_and_set_clears():
  g = PauseGate()
  g.update(True, True, A); g.update(True, False, B)
  assert g.update(True, True, B)
  assert not g.update(False, False, B)
  assert not g.update(False, False, A)


def test_no_guidance_stays_paused():
  g = PauseGate()
  assert g.update(True, True, ("", 0))
  assert g.update(True, False, ("", 0))


def test_helpers():
  assert guidance_of(NS(szTBTMainText="Turn right", xTurnInfo=2)) == ("Turn right", 2)
  assert guidance_of(None) is None
  assert cancel_pressed([NS(type="cancel", pressed=True)])
  assert not cancel_pressed([NS(type="cancel", pressed=False), NS(type="accelCruise", pressed=True)])


def test_highway_fallback():
  h = HighwayFallback()
  assert h.update(True, False, 0, 0)
  assert not h.update(False, True, 100, 30)            # explicit app category wins
  assert HighwayFallback().update(None, True, 0, 0)
  h = HighwayFallback()
  assert not h.update(None, False, 80, 10)             # 80 km/h limit but crawling: not yet
  assert h.update(None, False, 80, 15)                 # 54 km/h on an 80 road
  assert h.update(None, False, 80, 1)                  # traffic jam keeps it
  assert not h.update(None, False, 70, 20)             # limit dropped: local road
  assert not h.update(None, False, 80, 5)              # a stale 80 on a slow street stays off
  assert not HighwayFallback().update(None, False, None, 30)


def test_press_without_lamp_only_turns_cruise_off():
  g = PauseGate()
  assert not g.update(True, True, A, lamp_on=False)
  assert not g.update(True, False, A, lamp_on=True)   # a later auto lamp is not cancelled by the old press
  assert g.update(True, True, A, lamp_on=True)        # pressing while lit cancels it


def test_unknown_guidance_keeps_the_pause_and_does_not_flap():
  g = PauseGate()
  assert g.update(True, True, None, lamp_on=True)
  assert g.update(True, False, None, lamp_on=False)
  assert g.update(True, False, None, lamp_on=True)
