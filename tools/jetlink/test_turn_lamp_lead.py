"""The turn lamp may lead the turn lane; it never steers and never joins a fork or TBT change."""
import math
import pytest
from blink_turn_journey import TurnJourney, early_distance, atc_direction
from blink_policy import AutomaticSignals, Policy


def test_lead_distance_follows_turn_lane_length_and_speed():
  assert early_distance(40., 9.7) == pytest.approx(70. + 3*40/3.6)
  assert early_distance(60., 17.5) == pytest.approx(200. + 3*17.5)
  assert early_distance(50., 25.) == pytest.approx(135. + 75.)
  assert early_distance(130., 30.) == 300.
  assert early_distance(0., 10.) is None and early_distance(math.nan, 10.) is None


def test_only_turn_items_lead_never_forks():
  assert atc_direction("atc left") == "left" and atc_direction("turn right prepare") == "right"
  assert atc_direction("fork left") is None and atc_direction("fork right prepare") is None
  assert atc_direction("") is None and atc_direction("straight") is None


def journey():
  j = TurnJourney()
  def step(now, atc, distance, travel, lead=150., allowed=True, angle=0., heading=0., speed=10.):
    return j.update(now, 2, True, 0., "none", atc, travel=(0, travel), distance=distance, speed=speed, angle=angle,
                    heading=heading, pressed=False, torque=0., lead=lead, lead_allowed=allowed)
  step(0., "", 999., 0.)
  return j, step


def test_lamp_starts_at_lead_distance_without_an_audio_cue():
  j, s = journey()
  assert s(1., "atc left", 160., 0.) is None
  assert s(2., "atc left", 149., 11.) == ("turn", "left")
  assert j.active["early"] and j.active["turn"] == 160.


@pytest.mark.parametrize("atc", ["fork right", "straight", ""])
def test_forks_and_other_items_do_not_lead(atc):
  j, s = journey()
  assert s(1., atc, 100., 0.) is None


def test_running_tbt_change_keeps_the_lamp():
  j, s = journey()
  assert s(1., "atc right", 100., 0., allowed=False) is None


def test_navigation_withdrawal_cancels_before_the_corner_but_tolerates_a_blip():
  j, s = journey()
  assert s(1., "atc right", 120., 0.)
  assert s(1.5, "", 999., 5.)
  assert s(1.6, "atc right", 110., 10.)
  assert s(2.0, "none", 999., 14.)
  assert s(3.1, "none", 999., 25.) is None and j.reason == "navigation"


def test_completed_turn_is_not_restarted_but_the_next_turn_leads():
  j, s = journey()
  assert s(1., "atc left", 100., 0.)
  assert s(5., "turn left", 5., 95., angle=120., heading=-1.)
  assert s(6., "turn left", 1., 99., angle=30., heading=-1.6) is None and j.reason == "completed"
  assert s(6.1, "turn left", 1., 99.2) is None
  assert s(7., "atc right", 66., 105.) == ("turn", "right")


def test_early_lamp_is_a_turn_hold_never_a_lane_request():
  auto, policy = AutomaticSignals(), Policy()
  policy.update(0., 2, True, [], 10., 0., "drive", False)
  result = None
  for i, (atc, d) in enumerate([("", 999.), ("atc left", 140.), ("atc left", 130.)]):
    result = auto.update(float(i), 2, True, 0., "none", atc, "none", None, speed=10., angle=0., heading=0., distance=d,
                         travel=(0, 10.*i), use_travel=True, lead=150.)
    hold = policy.update(float(i), 2, True, [], 10., 0., "drive", False, result)[1]
  assert result == ("turn", "left") and hold["source"] == "turn"


def test_tbt_perception_grace_never_covers_safety(monkeypatch):
  import blink_tbt
  t = blink_tbt.TbtBlinker()
  parts = {"v": (True, True)}
  monkeypatch.setattr(blink_tbt, "candidate_parts", lambda *a: parts["v"])
  assert t.admitted(0., None, None, None, 500.)
  parts["v"] = (True, False)
  assert t.admitted(.1, None, None, None, 500.) and t.admitted(.39, None, None, None, 500.)
  assert not t.admitted(.41, None, None, None, 500.)
  parts["v"] = (True, True)
  assert t.admitted(.5, None, None, None, 500.)
  parts["v"] = (False, True)
  assert not t.admitted(.55, None, None, None, 500.)
