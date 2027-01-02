//! Fork-prepare lamp: the indicator toward a fork while ATC asks for the lane
//! change to it. Lamp only; steering and the lane change keep their own gates.
//!
//! The turn journey never leads a fork and the lane lamp waits for
//! laneChangeStarting, so on 112 drives (to 12/31) the lamp was off for the
//! whole 9 min ATC spent in preLaneChange toward a fork. preLaneChange there
//! toggles on and off (154 pieces, most under 2 s), so the lamp holds across
//! short gaps instead of following it.

use super::Side;

/// Not started this close to the fork (m): too late to be a lane change.
pub const START_MIN_M: f64 = 30.;
/// Lamp kept through a preLaneChange gap this long (s).
pub const GAP_S: f64 = 2.;
/// After the lane change has run, off this soon once ATC stops asking (s).
pub const DONE_GAP_S: f64 = 1.;
/// At most this long lit per fork item (s).
pub const CAP_S: f64 = 20.;
/// Below this speed (m/s) the lamp does not run (carrot's lane-change floor).
pub const MIN_SPEED: f64 = 10. / 3.6;

pub struct ForkInput<'a> {
    pub now: f64,
    /// carrotMan atcType.
    pub atc_type: &'a str,
    /// modelV2.meta laneChangeState name.
    pub lane_change_state: &'a str,
    /// modelV2.meta laneChangeDirection.
    pub direction: Option<Side>,
    /// carrotMan xDistToTurn (m).
    pub distance: f64,
    pub speed: f64,
    /// Automatic indicators allowed (not paused, fresh inputs) and lateral active.
    pub valid: bool,
}

#[derive(Debug, Default)]
pub struct ForkLamp {
    side: Option<Side>,
    item: String,
    lit_s: f64,
    missing_s: f64,
    changed: bool,
    last: Option<f64>,
}

fn fork_side(atc_type: &str) -> Option<Side> {
    match atc_type {
        "fork left" => Some(Side::Left),
        "fork right" => Some(Side::Right),
        _ => None,
    }
}

impl ForkLamp {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    pub fn active(&self) -> Option<Side> {
        self.side
    }

    pub fn update(&mut self, i: ForkInput<'_>) -> Option<Side> {
        let dt = self.last.map_or(0., |t| (i.now - t).clamp(0., 0.5));
        self.last = Some(i.now);
        if i.atc_type != self.item {
            self.item = i.atc_type.to_owned();
            self.lit_s = 0.;
        }
        let fork = fork_side(i.atc_type);
        let wanted = fork.is_some()
            && matches!(i.lane_change_state, "preLaneChange" | "laneChangeStarting")
            && i.direction == fork;
        let ok = i.valid && i.speed.is_finite() && i.speed >= MIN_SPEED;
        if let Some(side) = self.side {
            if i.lane_change_state == "laneChangeStarting" {
                self.changed = true;
            }
            self.missing_s = if wanted { 0. } else { self.missing_s + dt };
            let gap = if self.changed && i.lane_change_state == "off" {
                DONE_GAP_S
            } else {
                GAP_S
            };
            if fork == Some(side) && ok && self.lit_s < CAP_S && self.missing_s <= gap {
                self.lit_s += dt;
                return Some(side);
            }
            self.side = None;
        }
        if wanted && ok && i.distance.is_finite() && i.distance >= START_MIN_M && self.lit_s < CAP_S
        {
            self.side = fork;
            self.missing_s = 0.;
            self.changed = false;
        }
        self.side
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Run {
        lamp: ForkLamp,
        now: f64,
    }

    impl Run {
        fn new() -> Self {
            Self {
                lamp: ForkLamp::default(),
                now: 100.,
            }
        }
        /// `seconds` of 20 Hz updates; the lamp of the last one.
        fn run(
            &mut self,
            seconds: f64,
            atc: &str,
            state: &str,
            dir: Option<Side>,
            dist: f64,
        ) -> Option<Side> {
            let mut out = None;
            for _ in 0..(seconds * 20.).round() as usize {
                self.now += 0.05;
                out = self.lamp.update(ForkInput {
                    now: self.now,
                    atc_type: atc,
                    lane_change_state: state,
                    direction: dir,
                    distance: dist,
                    speed: 60. / 3.6,
                    valid: true,
                });
            }
            out
        }
    }

    const R: Option<Side> = Some(Side::Right);
    const L: Option<Side> = Some(Side::Left);

    #[test]
    fn lights_toward_the_fork_while_atc_waits_for_the_change() {
        let mut r = Run::new();
        assert_eq!(r.run(1., "fork right", "preLaneChange", R, 200.), R);
        assert_eq!(r.run(1., "fork left", "preLaneChange", L, 200.), L);
    }

    #[test]
    fn holds_through_short_gaps_and_ends_after_a_long_one() {
        let mut r = Run::new();
        assert_eq!(r.run(1., "fork right", "preLaneChange", R, 200.), R);
        assert_eq!(
            r.run(1.5, "fork right", "off", None, 190.),
            R,
            "1.5 s gap kept"
        );
        assert_eq!(r.run(1., "fork right", "preLaneChange", R, 180.), R);
        assert_eq!(
            r.run(2.5, "fork right", "off", None, 170.),
            None,
            "2.5 s gap ends it"
        );
    }

    #[test]
    fn goes_off_soon_after_the_lane_change_and_with_the_item() {
        let mut r = Run::new();
        r.run(1., "fork right", "preLaneChange", R, 200.);
        r.run(2., "fork right", "laneChangeStarting", R, 180.);
        assert_eq!(r.run(0.5, "fork right", "off", None, 160.), R);
        assert_eq!(r.run(1., "fork right", "off", None, 150.), None);
        let mut r = Run::new();
        r.run(1., "fork right", "preLaneChange", R, 60.);
        assert_eq!(r.run(0.1, "straight", "preLaneChange", R, 60.), None);
    }

    #[test]
    fn never_starts_late_wrong_way_slow_paused_or_on_other_items() {
        let mut r = Run::new();
        assert_eq!(r.run(1., "fork right", "preLaneChange", R, 25.), None);
        assert_eq!(r.run(1., "fork right", "preLaneChange", L, 200.), None);
        assert_eq!(
            r.run(1., "fork right prepare", "preLaneChange", R, 400.),
            None
        );
        assert_eq!(
            r.run(1., "fork right canceled", "preLaneChange", R, 200.),
            None
        );
        assert_eq!(r.run(1., "atc right", "preLaneChange", R, 200.), None);
        let mut lamp = ForkLamp::default();
        let mut input = |speed: f64, valid: bool, now: f64| {
            lamp.update(ForkInput {
                now,
                atc_type: "fork right",
                lane_change_state: "preLaneChange",
                direction: R,
                distance: 200.,
                speed,
                valid,
            })
        };
        assert_eq!(input(5. / 3.6, true, 1.), None);
        assert_eq!(input(60. / 3.6, false, 1.05), None);
        assert_eq!(input(60. / 3.6, true, 1.1), R);
        assert_eq!(
            input(60. / 3.6, false, 1.15),
            None,
            "a pause ends it at once"
        );
    }

    #[test]
    fn at_most_twenty_seconds_per_fork() {
        let mut r = Run::new();
        assert_eq!(r.run(19., "fork right", "preLaneChange", R, 300.), R);
        assert_eq!(r.run(2., "fork right", "preLaneChange", R, 250.), None);
        assert_eq!(
            r.run(5., "fork right", "preLaneChange", R, 200.),
            None,
            "not again on that fork"
        );
    }
}
