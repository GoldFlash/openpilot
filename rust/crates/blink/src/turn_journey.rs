//! TBT turn lifetime anchored to wheel-speed distance, with driver abort
//! evidence. Port of carrot's `tools/jetlink/blink_turn_journey.py`.
use super::Side;

/// Lamp lead cap (m).
pub const EARLY_MAX_M: f64 = 300.;
/// Navigation withdrawing an early turn this long before the corner cancels it.
pub const EARLY_CANCEL_SEC: f64 = 1.0;

/// Lamp lead: an assumed turn-lane length for the road, plus 3 s of travel.
///
/// Turn lanes measured on the owner's routes: about 65 m on a 40 km/h road and
/// 200 m on a 60 km/h road. Lamp only; steering keeps its own ATC distances.
pub fn early_distance(limit_kph: f64, speed: f64) -> Option<f64> {
    if !(limit_kph.is_finite() && speed.is_finite()) || limit_kph <= 0. {
        return None;
    }
    let lane = 70. + (200. - 70.) * ((limit_kph - 40.) / 20.).clamp(0., 1.);
    Some((lane + 3. * (limit_kph / 3.6).max(speed)).clamp(30., EARLY_MAX_M))
}

/// Lamp lead before ATC starts slowing for a turn (s of travel).
pub const SLOWDOWN_LEAD_S: f64 = 2.;
/// carrot-man `RIGHT_TURN_MAX_KPH` / `RIGHT_TURN_EXTRA_END_M`: a city right
/// turn slows to at most this, reached this many metres sooner.
pub const RIGHT_TURN_MAX_KPH: f64 = 15.;
pub const RIGHT_TURN_EXTRA_END_M: f64 = 15.;

/// Where ATC starts slowing for the turn ahead, plus `SLOWDOWN_LEAD_S`.
///
/// carrot-man `auto_turn` asks `sqrt(vt^2 + 2 a (d - end - 2 vt))` for the
/// turn at speed `vt` (`AutoTurnControlSpeedTurn`), `end` =
/// `AutoTurnControlTurnEnd` x `vt` / 3.6 (+15 m for a right turn), `a` =
/// `AutoNaviSpeedDecelRate` / 100. On 40 km/h roads driven at 50 km/h the
/// turn-lane lead (113 m) came after that (about 120 m) in 5 of 65 right turns.
/// Lamp only; `None` when there is nothing to slow for.
pub fn slowdown_distance(
    atc_type: &str,
    speed: f64,
    turn_speed_kph: f64,
    turn_end: f64,
    decel: f64,
) -> Option<f64> {
    let side = atc_direction(atc_type)?;
    if ![speed, turn_speed_kph, turn_end, decel]
        .iter()
        .all(|v| v.is_finite())
        || turn_speed_kph <= 0.
        || turn_end < 0.
        || decel <= 0.
    {
        return None;
    }
    let (kph, extra) = if side == Side::Right && turn_speed_kph > RIGHT_TURN_MAX_KPH {
        (RIGHT_TURN_MAX_KPH, RIGHT_TURN_EXTRA_END_M)
    } else {
        (turn_speed_kph, 0.)
    };
    let target = kph / 3.6;
    if speed <= target {
        return None;
    }
    let brake = (speed * speed - target * target) / (2. * decel);
    let start = turn_end * target + extra + 2. * target + brake;
    Some((start + SLOWDOWN_LEAD_S * speed).min(EARLY_MAX_M))
}

/// Turn direction of an ATC item (never a fork).
pub fn atc_direction(atc_type: &str) -> Option<Side> {
    [Side::Left, Side::Right].into_iter().find(|side| {
        let name = side.name();
        [
            format!("turn {name}"),
            format!("atc {name}"),
            format!("turn {name} prepare"),
            format!("atc {name} prepare"),
        ]
        .iter()
        .any(|item| item == atc_type)
    })
}

#[derive(Debug, Default)]
pub struct Travel {
    previous: Option<(f64, f64)>,
    distance: f64,
    epoch: u64,
}
impl Travel {
    /// `(epoch, distance)`; a new epoch starts after any gap or invalid speed.
    pub fn update(&mut self, now: f64, speed: f64, valid: bool) -> Option<(u64, f64)> {
        self.update_stopped(now, speed, valid, false)
    }

    /// carrot `Travel.update(standstill=..., gear=...)`: the filtered
    /// estimate can cross zero while the wheels confirm a D stop; keep the
    /// distance anchor through that noise, including a long red light.
    pub fn update_stopped(
        &mut self,
        now: f64,
        speed: f64,
        valid: bool,
        stopped_in_drive: bool,
    ) -> Option<(u64, f64)> {
        let speed = if stopped_in_drive && -0.1 < speed && speed < 0. {
            0.
        } else {
            speed
        };
        let old = self.previous;
        self.previous = (valid && speed.is_finite() && speed >= 0.).then_some((now, speed));
        let Some(current) = self.previous else {
            self.epoch += 1;
            return None;
        };
        if old.is_some_and(|(at, _)| !(now - at > 0. && now - at <= 0.35)) {
            self.epoch += 1;
            return None;
        }
        if let Some((at, old_speed)) = old {
            self.distance += (current.1 + old_speed) * 0.5 * (now - at);
        }
        Some((self.epoch, self.distance))
    }
}

#[derive(Clone, Debug)]
pub struct Active {
    pub direction: Side,
    start: f64,
    end: f64,
    turn: f64,
    epoch: u64,
    heading: f64,
    rotation: f64,
    pub entered: bool,
    centred: Option<f64>,
    peak_angle: f64,
    /// Started from navigation ahead of the turn lane, not from the audio cue.
    pub early: bool,
    mismatch: Option<f64>,
}

#[derive(Debug, Default)]
pub struct TurnJourney {
    cue: Option<f64>,
    mode: Option<i32>,
    pub active: Option<Active>,
    pub pending: Option<(Side, f64)>,
    pub reason: &'static str,
    pub cancelled_until: f64,
    /// `(epoch, turn, side)` of the last completed turn, so it is not led again.
    finished: Option<(u64, f64, Side)>,
}

pub struct JourneyInput<'a> {
    pub now: f64,
    pub mode: i32,
    pub valid: bool,
    pub cue: f64,
    pub direction: Option<Side>,
    pub atc_type: &'a str,
    pub travel: Option<(u64, f64)>,
    pub distance: Option<f64>,
    pub speed: f64,
    pub angle: f64,
    pub heading: Option<f64>,
    pub pressed: bool,
    pub torque: f64,
    /// Lamp lead distance (m); `None` leaves only the audio cue.
    pub lead: Option<f64>,
    /// False while a TBT lane change owns the lamp.
    pub lead_allowed: bool,
}

impl TurnJourney {
    pub fn new() -> Self {
        Self {
            reason: "idle",
            ..Self::default()
        }
    }

    fn start(
        &mut self,
        now: f64,
        direction: Side,
        distance: f64,
        travel: (u64, f64),
        heading: f64,
        early: bool,
    ) {
        self.active = Some(Active {
            direction,
            start: now,
            end: travel.1 + distance + 30.,
            turn: travel.1 + distance,
            epoch: travel.0,
            heading,
            rotation: 0.,
            entered: false,
            centred: None,
            peak_angle: 0.,
            early,
            mismatch: None,
        });
        self.reason = "approach";
    }

    pub fn update(&mut self, i: JourneyInput<'_>) -> Option<Side> {
        let previous = self.cue.replace(i.cue);
        let changed = self.mode != Some(i.mode);
        self.mode = Some(i.mode);
        let (Some(travel), Some(heading)) = (i.travel, i.heading) else {
            self.reset("inputs");
            return None;
        };
        if !i.valid
            || i.mode == 0
            || changed
            || ![i.now, i.cue, i.speed, i.angle, heading, i.torque, travel.1]
                .iter()
                .all(|v| v.is_finite())
        {
            self.reset("inputs");
            return None;
        }
        let fresh = previous.is_some_and(|p| p != i.cue)
            && (0. ..0.35).contains(&(i.now - i.cue))
            && i.direction.is_some_and(|d| i.atc_type == d.turn())
            && i.distance
                .is_some_and(|d| d.is_finite() && (0. ..=250.).contains(&d))
            && i.now >= self.cancelled_until;
        if fresh {
            let direction = i.direction.expect("checked");
            let distance = i.distance.expect("checked");
            if let Some(a) = &self.active {
                let next_turn = travel.1 + distance;
                // Repeated audio for the same approach must not push the end away.
                if next_turn > a.turn + 10. {
                    self.pending = Some((direction, next_turn));
                }
            } else {
                self.start(i.now, direction, distance, travel, heading, false);
            }
        }
        // Light the lamp ahead of the turn lane from navigation alone. This only
        // starts the lamp hold; ATC steering keeps its own admission and distances.
        let side = atc_direction(i.atc_type);
        if let (true, true, Some(side), Some(lead), Some(distance)) = (
            self.active.is_none(),
            i.lead_allowed,
            side,
            i.lead,
            i.distance,
        ) {
            // A turn the other way right after (12/09, 12/29 18:11: left, then
            // right 19 m on) is a new turn, not the finished one.
            let done = self.finished.is_some_and(|(epoch, turn, done_side)| {
                epoch == travel.0 && done_side == side && (travel.1 + distance - turn).abs() < 30.
            });
            if lead.is_finite()
                && distance.is_finite()
                && 0. < distance
                && distance <= lead
                && i.now >= self.cancelled_until
                && !done
            {
                self.start(i.now, side, distance, travel, heading, true);
            }
        }
        if let Some(a) = &mut self.active {
            if a.early && !a.entered && travel.1 < a.turn - 10. {
                if side == Some(a.direction) {
                    a.mismatch = None;
                    // Follow navigation's distance until the corner (reroutes, GPS drift).
                    if let Some(d) = i.distance.filter(|d| d.is_finite() && *d > 0.) {
                        a.turn = travel.1 + d;
                        a.end = a.turn + 30.;
                    }
                } else {
                    let since = *a.mismatch.get_or_insert(i.now);
                    if i.now - since >= EARLY_CANCEL_SEC {
                        self.reset("navigation");
                        return None;
                    }
                }
            }
        }
        let Some(a) = &mut self.active else {
            return None;
        };
        if a.epoch != travel.0 || i.now - a.start >= 300. {
            self.reset("route_or_distance");
            return None;
        }
        let sign = a.direction.sign();
        let turn = heading - a.heading;
        let delta = turn.sin().atan2(turn.cos()) * -sign;
        a.heading = heading;
        if i.speed >= 1. / 3.6 {
            a.rotation += delta;
        }
        a.peak_angle = a.peak_angle.max(i.angle * sign);
        a.entered |= i.angle * sign >= 30. && a.rotation >= 20f64.to_radians();
        // Steering through centre into the opposite direction abandons a turn.
        let opposite = a.peak_angle >= 30.
            && i.pressed
            && i.torque * sign < 0.
            && i.angle * sign < 0.
            && i.speed >= 1. / 3.6;
        if opposite {
            self.reset("driver_opposite");
            self.cancelled_until = i.now + 3.;
            return None;
        }
        let centred = i.angle.abs() <= 10. && i.speed >= 1. / 3.6;
        a.centred = if centred {
            Some(a.centred.unwrap_or(i.now))
        } else {
            None
        };
        let complete = a.centred.is_some_and(|since| i.now - since >= 0.4);
        // Only a turn with measured rotation and selected-side steering ends
        // on wheel return; approach waits must not end at a straight wheel.
        // Like a stalk's self-cancel, finish once the wheel has unwound to a
        // third of its peak (at least within 20 degrees) while moving.
        let returned = a.entered
            && a.peak_angle > 30.
            && i.angle.abs() <= 20f64.max(a.peak_angle / 3.)
            && i.speed >= 1. / 3.6;
        let expired = travel.1 >= a.end && (complete || travel.1 >= a.end + 30.);
        if returned || expired {
            self.finished = Some((a.epoch, a.turn, a.direction));
            self.active = None;
            self.reason = "completed";
            if let Some((next_direction, next_turn)) = self.pending.take() {
                if next_turn - travel.1 > -30. && next_turn - travel.1 <= 250. {
                    self.start(
                        i.now,
                        next_direction,
                        next_turn - travel.1,
                        travel,
                        heading,
                        false,
                    );
                }
            }
        }
        if let Some(a) = &self.active {
            self.reason = if a.entered { "turning" } else { "approach" };
            return Some(a.direction);
        }
        None
    }

    fn reset(&mut self, reason: &'static str) {
        self.active = None;
        self.pending = None;
        self.reason = reason;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lead_distance_follows_turn_lane_length_and_speed() {
        let near = |a: Option<f64>, b: f64| (a.unwrap() - b).abs() < 1e-9;
        assert!(near(early_distance(40., 9.7), 70. + 3. * 40. / 3.6));
        assert!(near(early_distance(60., 17.5), 200. + 3. * 17.5));
        assert!(near(early_distance(50., 25.), 135. + 75.));
        assert!(near(early_distance(130., 30.), 300.));
        assert!(early_distance(0., 10.).is_none() && early_distance(f64::NAN, 10.).is_none());
    }

    #[test]
    fn only_turn_items_lead_never_forks() {
        assert_eq!(atc_direction("atc left"), Some(Side::Left));
        assert_eq!(atc_direction("turn right prepare"), Some(Side::Right));
        for item in ["fork left", "fork right prepare", "", "straight"] {
            assert_eq!(atc_direction(item), None, "{item}");
        }
    }

    struct J(TurnJourney);
    impl J {
        fn new() -> Self {
            let mut j = J(TurnJourney::new());
            j.step(0., "", 999., 0., true, 0., 0.);
            j
        }
        #[allow(clippy::too_many_arguments)]
        fn step(
            &mut self,
            now: f64,
            atc: &str,
            distance: f64,
            travel: f64,
            allowed: bool,
            angle: f64,
            heading: f64,
        ) -> Option<Side> {
            self.0.update(JourneyInput {
                now,
                mode: 2,
                valid: true,
                cue: 0.,
                direction: None,
                atc_type: atc,
                travel: Some((0, travel)),
                distance: Some(distance),
                speed: 10.,
                angle,
                heading: Some(heading),
                pressed: false,
                torque: 0.,
                lead: Some(150.),
                lead_allowed: allowed,
            })
        }
    }

    #[test]
    fn lamp_starts_at_lead_distance_without_an_audio_cue() {
        let mut j = J::new();
        assert_eq!(j.step(1., "atc left", 160., 0., true, 0., 0.), None);
        assert_eq!(
            j.step(2., "atc left", 149., 11., true, 0., 0.),
            Some(Side::Left)
        );
        let a = j.0.active.as_ref().unwrap();
        assert!(a.early && a.turn == 160.);
    }

    #[test]
    fn forks_other_items_and_a_running_tbt_change_do_not_lead() {
        for atc in ["fork right", "straight", ""] {
            assert_eq!(
                J::new().step(1., atc, 100., 0., true, 0., 0.),
                None,
                "{atc}"
            );
        }
        assert_eq!(
            J::new().step(1., "atc right", 100., 0., false, 0., 0.),
            None
        );
    }

    #[test]
    fn navigation_withdrawal_cancels_before_the_corner_but_tolerates_a_blip() {
        let mut j = J::new();
        assert!(j.step(1., "atc right", 120., 0., true, 0., 0.).is_some());
        assert!(j.step(1.5, "", 999., 5., true, 0., 0.).is_some());
        assert!(j.step(1.6, "atc right", 110., 10., true, 0., 0.).is_some());
        assert!(j.step(2.0, "none", 999., 14., true, 0., 0.).is_some());
        assert_eq!(j.step(3.1, "none", 999., 25., true, 0., 0.), None);
        assert_eq!(j.0.reason, "navigation");
    }

    #[test]
    fn completed_turn_is_not_restarted_but_the_next_turn_leads() {
        let mut j = J::new();
        assert!(j.step(1., "atc left", 100., 0., true, 0., 0.).is_some());
        assert!(j.step(5., "turn left", 5., 95., true, 120., -1.).is_some());
        assert_eq!(j.step(6., "turn left", 1., 99., true, 30., -1.6), None);
        assert_eq!(j.0.reason, "completed");
        assert_eq!(j.step(6.1, "turn left", 1., 99.2, true, 0., -1.6), None);
        assert_eq!(
            j.step(7., "atc right", 66., 105., true, 0., -1.6),
            Some(Side::Right)
        );
    }

    #[test]
    fn a_turn_the_other_way_right_after_a_completed_one_leads_at_once() {
        let mut j = J::new();
        assert!(j.step(1., "atc left", 100., 0., true, 0., 0.).is_some());
        assert!(j.step(5., "turn left", 5., 95., true, 120., -1.).is_some());
        assert_eq!(j.step(6., "turn right", 12., 99., true, 30., -1.6), None);
        assert_eq!(j.0.reason, "completed");
        assert_eq!(
            j.step(6.1, "turn right", 11.8, 99.2, true, 0., -1.6),
            Some(Side::Right)
        );
    }

    #[test]
    fn the_lamp_leads_the_atc_slowdown_by_two_seconds() {
        // 50 km/h toward a right turn: 25 km/h setting capped at 15, end 6 s.
        let v = 50. / 3.6;
        let t = 15. / 3.6;
        let want = 6. * t + 15. + 2. * t + (v * v - t * t) / 2.4 + 2. * v;
        let got = slowdown_distance("atc right", v, 25., 6., 1.2).unwrap();
        assert!((got - want).abs() < 1e-9 && got > 140., "{got}");
        // A left turn keeps 25 km/h and its end.
        let t = 25. / 3.6;
        let want = 6. * t + 2. * t + (v * v - t * t) / 2.4 + 2. * v;
        let got = slowdown_distance("turn left", v, 25., 6., 1.2).unwrap();
        assert!((got - want).abs() < 1e-9);
        // Already slow, not a turn, or bad settings: nothing.
        assert_eq!(slowdown_distance("atc right", 4., 25., 6., 1.2), None);
        assert_eq!(slowdown_distance("fork right", v, 25., 6., 1.2), None);
        assert_eq!(slowdown_distance("atc right", v, 0., 6., 1.2), None);
        assert_eq!(slowdown_distance("atc right", v, 25., 6., 0.), None);
        assert_eq!(
            slowdown_distance("atc right", 80., 25., 6., 1.2),
            Some(EARLY_MAX_M)
        );
    }

    #[test]
    fn no_lead_keeps_the_audio_cue_only() {
        let mut j = TurnJourney::new();
        let input = |now: f64, atc: &'static str| JourneyInput {
            now,
            mode: 2,
            valid: true,
            cue: 0.,
            direction: None,
            atc_type: atc,
            travel: Some((0, now * 10.)),
            distance: Some(100.),
            speed: 10.,
            angle: 0.,
            heading: Some(0.),
            pressed: false,
            torque: 0.,
            lead: None,
            lead_allowed: true,
        };
        j.update(input(0., ""));
        assert_eq!(j.update(input(0.1, "atc left")), None);
    }
}
