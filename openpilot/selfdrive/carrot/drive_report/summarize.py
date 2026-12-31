#!/usr/bin/env python3
"""Summarize one finished drive into a small JSON report.

The report keeps what is needed to tune the car to the driver: the moments the
driver stepped in (steering, gas, brake, own blinker), blinker timing, hard
deceleration, curve speed, alerts and the numeric settings in use. It never
stores GPS positions, street names or device identifiers.

Usage: summarize.py <route> <out.json> [realdata_dir]
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
import time
from collections import Counter

MPH = 2.23694
MAX_EVENTS = 80

REALDATA = "/data/media/0/realdata"
MODEL_SELECTION = "/data/media/0/carrot/models/boot-selection.json"

# Keys that can identify the device, the person or places; never reported.
SENSITIVE_KEY = re.compile(r"dongle|serial|imei|iccid|token|key|secret|password|github|gps|location|home|work|"
                           r"destination|navi.*(addr|dest)|mapbox|ssh|email|phone|vin|lat$|lon$|pid$", re.I)
NUMERIC_VALUE = re.compile(r"^-?\d{1,7}(\.\d{1,4})?$")


def _g(obj, name, default=None):
  try:
    return getattr(obj, name)
  except Exception:
    return default


def _hms(t: float) -> str:
  return time.strftime("%H:%M:%S", time.localtime(t))


class Summarizer:
  """Feed it log messages in time order with feed(); read result()."""

  def __init__(self):
    self.st: dict = {"enabled": False, "latActive": False, "longActive": False, "cc_L": False, "cc_R": False}
    self.events: dict[str, list] = {k: [] for k in (
      "steer_override", "gas_override", "brake_override", "disengage", "lamp", "commanded_not_lit",
      "hard_decel", "limit_drop", "curve")}
    self.dropped = Counter()
    self.alerts = Counter()
    self.totals = Counter()
    self.open: dict[str, dict] = {}
    self.t0 = None
    self.t_last = None
    self.prev_cs_t = None
    self.git = {}
    self.last_alert = ""

  # ---- helpers -------------------------------------------------------------
  def _ctx(self) -> dict:
    s = self.st
    lead = s.get("lead")
    return {
      "v_mph": round(s.get("v", 0.0) * MPH, 1),
      "road_limit": s.get("roadLim"),
      "set_speed_mph": round(s.get("vcruise", 0.0) * 0.6214),
      "atc": s.get("atc") or "",
      "turn_info": s.get("turnInfo"),
      "dist_to_turn_m": s.get("distTurn"),
      "speed_source": s.get("dsrdSrc") or "",
      "lane_change": s.get("lcState") or "",
      "lead_m": round(lead[0], 1) if lead else None,
      "lead_rel_mph": round(lead[1] * MPH, 1) if lead else None,
    }

  def _add(self, kind: str, ev: dict):
    if len(self.events[kind]) < MAX_EVENTS:
      self.events[kind].append(ev)
    else:
      self.dropped[kind] += 1
    self.totals[kind] += 1

  def _episode(self, name: str, active: bool, t: float, on_start=None, on_tick=None, on_end=None, min_dur=0.0):
    ep = self.open.get(name)
    if active and ep is None:
      ep = {"t": t, "start": on_start() if on_start else {}}
      self.open[name] = ep
    if active and on_tick:
      on_tick(ep)
    if not active and ep is not None:
      del self.open[name]
      dur = t - ep["t"]
      if dur >= min_dur and on_end:
        on_end(ep, dur, t)

  # ---- input ---------------------------------------------------------------
  def feed(self, t: float, which: str, msg) -> None:
    if self.t0 is None:
      self.t0 = t
    self.t_last = t
    s = self.st
    if which == "carState":
      self._car_state(t, msg)
    elif which == "carControl":
      s.update(cc_L=bool(_g(msg, "leftBlinker", False)), cc_R=bool(_g(msg, "rightBlinker", False)),
               latActive=bool(_g(msg, "latActive", False)), longActive=bool(_g(msg, "longActive", False)))
    elif which == "selfdriveState":
      enabled = bool(_g(msg, "enabled", False))
      if s["enabled"] and not enabled:
        self._disengage(t)
      s["enabled"] = enabled
      text = str(_g(msg, "alertText1", "") or "").strip()
      if text and text != self.last_alert:
        self.alerts[text[:60]] += 1
      self.last_alert = text
    elif which == "controlsState":
      s["curv"] = float(_g(msg, "curvature", 0.0) or 0.0)
    elif which == "carrotMan":
      s.update(atc=str(_g(msg, "atcType", "") or ""), turnInfo=_g(msg, "xTurnInfo"), distTurn=_g(msg, "xDistToTurn"),
               dsrdSrc=str(_g(msg, "desiredSource", "") or ""), vTurn=_g(msg, "vTurnSpeed"),
               spdType=_g(msg, "xSpdType"), spdLim=_g(msg, "xSpdLimit"))
      lim = _g(msg, "nRoadLimitSpeed")
      old = s.get("roadLim")
      if s["enabled"] and old and lim and lim <= old - 10:
        self._add("limit_drop", {"time": _hms(t), "from": old, "to": lim, **self._ctx()})
      s["roadLim"] = lim
    elif which == "modelV2":
      s["lcState"] = str(_g(_g(msg, "meta"), "laneChangeState", ""))
    elif which == "longitudinalPlan":
      s.update(vTarget=_g(msg, "vTargetNow", 0.0), aTarget=_g(msg, "aTarget", 0.0))
    elif which == "radarState":
      lead = _g(msg, "leadOne")
      s["lead"] = (float(lead.dRel), float(lead.vRel)) if lead is not None and _g(lead, "status", False) else None
    elif which == "initData":
      self.git = {"commit": str(_g(msg, "gitCommit", "") or "")[:9], "branch": str(_g(msg, "gitBranch", "") or "")}

  def _car_state(self, t: float, cs) -> None:
    s = self.st
    v = float(_g(cs, "vEgo", 0.0) or 0.0)
    s.update(v=v, a=float(_g(cs, "aEgo", 0.0) or 0.0), vcruise=float(_g(cs, "vCruise", 0.0) or 0.0),
             steer=float(_g(cs, "steeringAngleDeg", 0.0) or 0.0))
    if self.prev_cs_t is not None:
      dt = min(max(t - self.prev_cs_t, 0.0), 0.2)
      self.totals["distance_m"] += v * dt
      if v > 0.5:
        self.totals["moving_s"] += dt
      if s["latActive"]:
        self.totals["steer_assist_s"] += dt
      if s["longActive"]:
        self.totals["speed_assist_s"] += dt
    self.prev_cs_t = t

    steer_pressed = bool(_g(cs, "steeringPressed", False))
    gas = bool(_g(cs, "gasPressed", False))
    brake = bool(_g(cs, "brakePressed", False))
    s["brake"] = brake
    s["gas"] = gas
    alat = s.get("curv", 0.0) * v * v

    def peak(key, value):
      def tick(ep):
        ep[key] = max(ep.get(key, 0.0), value)
      return tick

    self._episode("steer", steer_pressed and s["latActive"], t, self._ctx, peak("steer_max", abs(s["steer"])),
                  lambda ep, d, te: self._add("steer_override", {"time": _hms(ep["t"]), "dur_s": round(d, 1),
                                                                 "steer_max_deg": round(ep.get("steer_max", 0)),
                                                                 "alat": round(alat, 2), **ep["start"]}), 0.5)
    self._episode("gas", gas and s["enabled"], t, self._ctx, peak("v_max", v),
                  lambda ep, d, te: self._add("gas_override", {"time": _hms(ep["t"]), "dur_s": round(d, 1),
                                                               "v_max_mph": round(ep.get("v_max", 0) * MPH, 1),
                                                               "planned_mph": round((s.get("vTarget") or 0) * MPH, 1),
                                                               **ep["start"]}), 0.5)
    if brake and s["enabled"] and "brake" not in self.open:
      self._add("brake_override", {"time": _hms(t), "a": round(s["a"], 2), "planned_a": round(s.get("aTarget") or 0, 2),
                                   "planned_mph": round((s.get("vTarget") or 0) * MPH, 1), "alat": round(alat, 2),
                                   **self._ctx()})
    self._episode("brake", brake, t)

    # Hard deceleration while the car is driving itself.
    self._episode("decel", s["longActive"] and s["a"] < -2.0, t, self._ctx, lambda ep: ep.__setitem__("a_min", min(ep.get("a_min", 0), s["a"])),
                  lambda ep, d, te: self._add("hard_decel", {"time": _hms(ep["t"]), "dur_s": round(d, 1),
                                                             "a_min": round(ep.get("a_min", 0), 2), **ep["start"]}), 0.3)
    # Curves taken with assist on.
    self._episode("curve", s["latActive"] and abs(alat) > 1.5 and v > 5, t, self._ctx,
                  lambda ep: (ep.__setitem__("alat_max", max(ep.get("alat_max", 0), abs(alat))),
                              ep.__setitem__("driver", ep.get("driver", False) or brake or steer_pressed)),
                  lambda ep, d, te: self._add("curve", {"time": _hms(ep["t"]), "dur_s": round(d, 1),
                                                        "alat_max": round(ep.get("alat_max", 0), 2),
                                                        "curve_speed_mph": s.get("vTurn"),
                                                        "driver_stepped_in": ep.get("driver", False), **ep["start"]}), 1.0)

    # Blinkers: lamp is the real lamp (carState), command is carControl.
    for side in ("L", "R"):
      lamp = bool(_g(cs, "leftBlinker" if side == "L" else "rightBlinker", False))
      cmd = s["cc_" + side]
      self._blinker(t, side, lamp, cmd)

  def _blinker(self, t, side, lamp, cmd):
    s = self.st
    name = "left" if side == "L" else "right"

    def lamp_start():
      ctx = self._ctx()
      ctx["by"] = "comma" if s["cc_" + side] else "driver"
      return ctx

    def lamp_tick(ep):
      st = abs(s.get("steer", 0.0))
      if st > ep.get("steer_max", 0.0):
        ep["steer_max"], ep["t_steer_max"] = st, t

    def lamp_end(ep, dur, te):
      ev = {"time": _hms(ep["t"]), "side": name, "dur_s": round(dur, 1), "steer_max_deg": round(ep.get("steer_max", 0)), **ep["start"]}
      if ep.get("steer_max", 0) > 45:
        ev["on_after_turn_peak_s"] = round(te - ep["t_steer_max"], 1)
      self._add("lamp", ev)

    self._episode("lamp" + side, lamp, t, lamp_start, lamp_tick, lamp_end, 0.3)

    def cmd_tick(ep):
      ep["lit"] = ep.get("lit", False) or lamp

    def cmd_end(ep, dur, te):
      if not ep.get("lit"):
        self._add("commanded_not_lit", {"time": _hms(ep["t"]), "side": name, "dur_s": round(dur, 1), **ep["start"]})

    self._episode("cmd" + side, cmd, t, self._ctx, cmd_tick, cmd_end, 1.0)

  def _disengage(self, t):
    s = self.st
    cause = "brake" if s.get("brake") else "gas" if s.get("gas") else "other"
    self._add("disengage", {"time": _hms(t), "cause": cause, "last_alert": self.last_alert[:60], **self._ctx()})

  def result(self) -> dict:
    moving = self.totals.get("moving_s", 0.0) or 1.0
    totals = {
      "duration_min": round(((self.t_last or 0) - (self.t0 or 0)) / 60, 1),
      "distance_mi": round(self.totals.get("distance_m", 0.0) / 1609.34, 1),
      "moving_min": round(self.totals.get("moving_s", 0.0) / 60, 1),
      "steer_assist_pct": round(100 * self.totals.get("steer_assist_s", 0.0) / moving),
      "speed_assist_pct": round(100 * self.totals.get("speed_assist_s", 0.0) / moving),
    }
    totals.update({f"n_{k}": self.totals.get(k, 0) for k in self.events})
    return {
      "start": _hms(self.t0) if self.t0 else None,
      "end": _hms(self.t_last) if self.t_last else None,
      "git": self.git,
      "totals": totals,
      "alerts": dict(self.alerts.most_common(30)),
      "events": self.events,
      "events_dropped": dict(self.dropped),
    }


# ---- route level -------------------------------------------------------------
def route_segments(route: str, realdata: str = REALDATA) -> list[str]:
  segs = [d for d in glob.glob(os.path.join(realdata, f"{route}--*")) if os.path.isfile(os.path.join(d, "rlog.zst"))]
  return sorted(segs, key=lambda d: int(d.rsplit("--", 1)[1]))


def numeric_settings() -> dict:
  try:
    from openpilot.common.params import Params
    p = Params()
    keys = p.all_keys()
  except Exception:
    return {}
  out = {}
  for k in keys:
    name = k.decode() if isinstance(k, bytes) else str(k)
    if SENSITIVE_KEY.search(name):
      continue
    try:
      v = p.get(name)
    except Exception:
      continue
    if isinstance(v, bytes):
      try:
        v = v.decode()
      except Exception:
        continue
    if isinstance(v, bool):
      out[name] = int(v)
    elif isinstance(v, (int, float)):
      out[name] = v
    elif isinstance(v, str) and NUMERIC_VALUE.match(v.strip()):
      out[name] = float(v) if "." in v else int(v)
  return dict(sorted(out.items()))


def selected_model() -> str:
  try:
    with open(MODEL_SELECTION) as f:
      return str(json.load(f).get("selected", ""))
  except Exception:
    return ""


def summarize_route(route: str, realdata: str = REALDATA) -> dict:
  from openpilot.tools.lib.logreader import LogReader
  segs = route_segments(route, realdata)
  if not segs:
    raise FileNotFoundError(route)
  first_idx = int(segs[0].rsplit("--", 1)[1])
  wall0 = os.path.getmtime(os.path.join(segs[0], "rlog.zst")) - 60
  summ = Summarizer()
  wanted = {"carState", "carControl", "selfdriveState", "controlsState", "carrotMan", "modelV2", "longitudinalPlan",
            "radarState", "initData"}
  mono0 = None
  for seg in segs:
    idx = int(seg.rsplit("--", 1)[1])
    try:
      lr = LogReader(os.path.join(seg, "rlog.zst"))
      for m in lr:
        w = m.which()
        if w not in wanted:
          continue
        t = m.logMonoTime * 1e-9
        if mono0 is None:
          mono0 = t - (idx - first_idx) * 60.0
        summ.feed(wall0 + (t - mono0), w, getattr(m, w))
    except Exception as e:  # a damaged segment should not lose the whole drive
      summ.dropped["bad_segment"] += 1
      print(f"skip {seg}: {e}", file=sys.stderr)
  rep = summ.result()
  rep.update({"schema": 1, "route": route, "date": time.strftime("%Y-%m-%d", time.localtime(wall0 + 60)),
              "timezone": time.strftime("%Z"), "segments": len(segs), "model": selected_model(),
              "settings": numeric_settings()})
  return rep


def main(argv: list[str]) -> int:
  if len(argv) < 3:
    print(__doc__, file=sys.stderr)
    return 2
  rep = summarize_route(argv[1], argv[3] if len(argv) > 3 else REALDATA)
  tmp = argv[2] + ".tmp"
  with open(tmp, "w") as f:
    json.dump(rep, f, ensure_ascii=False, separators=(",", ":"))
  os.replace(tmp, argv[2])
  return 0


if __name__ == "__main__":
  sys.exit(main(sys.argv))
