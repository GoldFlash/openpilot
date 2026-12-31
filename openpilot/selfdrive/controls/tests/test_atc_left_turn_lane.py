"""ATC moves into a left-turn lane that opens on the left, including one bounded by yellow dashes."""
from types import SimpleNamespace as NS

import pytest

from openpilot.cereal import car, log
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper

LCS = log.LaneChangeState


@pytest.fixture
def drive(monkeypatch):
  monkeypatch.setattr("openpilot.selfdrive.controls.lib.desire_helper.Params", lambda: NS())
  monkeypatch.setattr("openpilot.selfdrive.controls.lib.desire_helper.CommandReader", lambda *a, **kw: NS(read=lambda **kw: None))
  monkeypatch.setattr("openpilot.selfdrive.controls.lib.desire_helper.read_json", lambda *a: {})
  helper = DesireHelper()
  helper._update_params_periodic = lambda indicator_settings=None: None
  helper._check_desire_state = lambda *args: None
  cs = car.CarState.new_message(canValid=True, gearShifter="drive", vEgo=17.0, tbtRearInputsAvailable=True,
                                tbtRightRearBlocked=False, leftLaneLine=24, rightLaneLine=11)
  md = log.ModelDataV2.new_message()
  # Single lane: the left side has no room yet.
  md.laneLines = [{"x": list(range(33)), "y": [y] * 33} for y in (-2.8, -1.8, 1.8, 5.4)]
  md.roadEdges = [{"x": list(range(33)), "y": [y] * 33} for y in (-2.8, 8.0)]
  md.laneLineProbs = [0.0, 1.0, 1.0, 1.0]
  md.meta.desireState = [0.0] * 8
  radar = log.RadarState.new_message()
  nav = NS(atcType="", carrotCmdIndex=0, carrotCmd="", carrotArg="")
  state = NS(h=helper, cs=cs, md=md, radar=radar, nav=nav, now=10.0)

  def step(n=1):
    for _ in range(n):
      state.now += 0.05
      cs.laneLineInfoMonoTime = int((state.now - 0.01) * 1e9)
      helper.update(cs, md, True, 0.5, nav, radar, atc_valid=True, indicator_valid=True)
    return helper.lane_change_state

  def open_left(line):
    cs.leftLaneLine = line
    md.laneLineProbs[0] = 1.0
    md.laneLines[0].y = [-5.4] * 33
    md.roadEdges[0].y = [-8.0] * 33

  monkeypatch.setattr("openpilot.selfdrive.controls.lib.desire_helper.time.monotonic", lambda: state.now)
  state.step, state.open_left = step, open_left
  step(30)
  yield state


def _approach(drive, atc="atc left"):
  drive.nav.atcType = atc
  assert drive.step(30) == LCS.preLaneChange
  assert drive.h.auto_lane_change_enable


@pytest.mark.parametrize("line", [10, 20, 25])
def test_opening_left_turn_lane_starts_without_torque(drive, line):
  _approach(drive)
  drive.open_left(line)
  assert drive.step(10) == LCS.laneChangeStarting
  assert drive.h.lane_change_direction == log.LaneChangeDirection.left
  assert not drive.cs.steeringPressed


@pytest.mark.parametrize("line", [21, 24, 22])
def test_yellow_solid_or_unknown_yellow_still_blocks(drive, line):
  _approach(drive)
  drive.open_left(line)
  assert drive.step(10) == LCS.preLaneChange


def test_left_fork_still_needs_the_driver(drive):
  _approach(drive, "fork left")
  drive.open_left(20)
  assert drive.step(10) == LCS.preLaneChange


@pytest.mark.parametrize("block", ["bsd", "front"])
def test_left_turn_lane_keeps_safety_gates(drive, block):
  _approach(drive)
  if block == "bsd":
    drive.cs.leftBlindspot = True
  else:
    drive.radar.leadsLeft = [{"status": True, "dRel": 8.0, "vRel": -10.0}]
  drive.open_left(20)
  assert drive.step(10) == LCS.preLaneChange


def test_yellow_dashes_only_admitted_for_a_left_turn(drive):
  drive.open_left(20)
  drive.nav.atcType = "fork left"
  drive.step(5)
  assert not drive.h.left.lane_change_available_geom
