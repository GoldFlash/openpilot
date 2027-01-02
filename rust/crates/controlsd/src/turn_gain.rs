//! Low-speed turn curvature gain (`TurnCurvGain`, %, 100 = off, 120 = 1.2x).
//!
//! In engaged intersection turns N16 asks for about half the curvature people
//! use. Across the users' drives (2026-12-11, 60-120 degree turns under
//! 30 km/h) people reach 0.10 1/m at +1.5 s after the turn starts, while the
//! model's request (`modelV2.action.desiredCurvature`) levels off at 0.055 on
//! the IONIQ 5 PE, below the 175 degree steering limit (0.066). Half of the
//! engaged turns end with the driver adding steering right after the turn
//! starts, at 40-66 degrees, so the limit is not what stops them. Where
//! drivers added steering, they turned 1.18x (IONIQ 5 PE), 1.28x (EV6),
//! 1.17x (IONIQ PHEV) and 1.01x (Niro) the model's request, as medians.
//!
//! The gain applies only while turning slowly: fully at or below `V_FULL`,
//! fading out by `V_OFF`, and only once the request is past `K_ON` (radius
//! 100 m), reaching full strength at `K_FULL` (radius 50 m). Lane keeping,
//! highway curves and lane changes stay as they are. The car's own steering
//! limits and `clip_curvature` still apply afterwards.

const V_FULL: f64 = 22. / 3.6;
const V_OFF: f64 = 32. / 3.6;
const K_ON: f64 = 0.01;
const K_FULL: f64 = 0.02;

/// Curvature after the gain: `gain` is `TurnCurvGain` / 100.
#[must_use]
pub fn apply(curvature: f64, speed: f64, gain: f64) -> f64 {
    if !gain.is_finite() || gain <= 1.0 || !curvature.is_finite() {
        return curvature;
    }
    if !speed.is_finite() || speed < 0. {
        return curvature;
    }
    let gain = gain.min(2.0);
    let by_speed = ((V_OFF - speed) / (V_OFF - V_FULL)).clamp(0., 1.);
    let by_curvature = ((curvature.abs() - K_ON) / (K_FULL - K_ON)).clamp(0., 1.);
    curvature * (1. + (gain - 1.) * by_speed * by_curvature)
}

/// City right turns (one owner's Sorento PHEV, 12/31 drives): in all 11 right
/// corners of 8-20 m radius the driver took over. Once the model turned, it
/// asked for about 70% of the curvature the driver then drove (median). A
/// replay of those corners put the car 3.0 m wide of the driven path at 1.0x
/// and 1.5 m at 1.2x; the one corner whose request was already enough cut
/// 2.0 m inside at 1.0x and 4.2 m at 1.2x.
pub const RIGHT_TURN_GAIN: f64 = 1.2;
/// The added curvature keeps the lateral acceleration at or below this: the
/// torque tuning's full-scale acceleration (LateralTorqueAccelFactor 2.5).
pub const RIGHT_TURN_MAX_ACCEL: f64 = 2.5;
/// The gain stays on this long after ATC moves past the turn point, for the
/// part of the corner after it.
pub const RIGHT_TURN_HOLD_S: f64 = 4.;

/// 1.2x curvature in a slow ATC right turn. Positive curvature turns right.
#[derive(Default)]
pub struct RightTurnGain {
    until: f64,
}

impl RightTurnGain {
    /// `atc` is the ATC item (`carrotMan.atcType`); `pressed` the driver's hand.
    pub fn apply(&mut self, now: f64, atc: &str, pressed: bool, curvature: f64, speed: f64) -> f64 {
        if pressed {
            self.until = 0.;
            return curvature;
        }
        if atc == "turn right" {
            self.until = now + RIGHT_TURN_HOLD_S;
        }
        if now >= self.until || !curvature.is_finite() || !speed.is_finite() || curvature <= 0. {
            return curvature;
        }
        let boosted = apply(curvature, speed.max(0.), RIGHT_TURN_GAIN);
        let cap = (RIGHT_TURN_MAX_ACCEL / speed.max(0.1).powi(2)).max(curvature);
        boosted.min(cap)
    }
}

#[cfg(test)]
mod tests {
    use super::{apply, RightTurnGain};

    #[test]
    fn a_slow_atc_right_turn_gets_1_2x_within_the_torque_accel() {
        let mut g = RightTurnGain::default();
        let v = 15. / 3.6;
        assert!((g.apply(0., "turn right", false, 0.05, v) - 0.06).abs() < 1e-12);
        // 0.13 1/m at 15 km/h is 2.26 m/s2; 1.2x would be 2.7: capped at 2.5.
        let capped = g.apply(0.1, "turn right", false, 0.13, v);
        assert!((capped - 2.5 / (v * v)).abs() < 1e-12, "{capped}");
        // A request already past the cap is left alone, never reduced.
        assert_eq!(g.apply(0.2, "turn right", false, 0.2, v), 0.2);
    }

    #[test]
    fn holds_past_the_turn_point_and_ends() {
        let mut g = RightTurnGain::default();
        let v = 15. / 3.6;
        g.apply(0., "turn right", false, 0.02, v);
        assert!(g.apply(3.9, "none", false, 0.05, v) > 0.05);
        assert_eq!(g.apply(4.1, "none", false, 0.05, v), 0.05);
    }

    #[test]
    fn never_left_fast_pressed_gentle_or_without_atc() {
        let mut g = RightTurnGain::default();
        let v = 15. / 3.6;
        assert_eq!(g.apply(0., "turn right", false, -0.05, v), -0.05);
        assert_eq!(g.apply(0., "turn right", false, 0.05, 40. / 3.6), 0.05);
        assert_eq!(g.apply(0., "turn right", false, 0.005, v), 0.005);
        assert_eq!(g.apply(0., "turn right", true, 0.05, v), 0.05);
        // The press also ends the hold.
        assert_eq!(g.apply(0.5, "none", false, 0.05, v), 0.05);
        let mut g = RightTurnGain::default();
        for atc in [
            "turn left",
            "atc right",
            "turn right prepare",
            "fork right",
            "none",
        ] {
            assert_eq!(g.apply(0., atc, false, 0.05, v), 0.05, "{atc}");
        }
        assert!(g.apply(0., "turn right", false, f64::NAN, v).is_nan());
    }

    #[test]
    fn off_at_one_hundred_percent() {
        assert_eq!(apply(0.05, 5., 1.0), 0.05);
        assert_eq!(apply(-0.05, 5., 0.0), -0.05);
    }

    #[test]
    fn full_gain_in_a_slow_turn_both_directions() {
        assert!((apply(0.055, 5., 1.2) - 0.066).abs() < 1e-12);
        assert!((apply(-0.055, 5., 1.2) + 0.066).abs() < 1e-12);
    }

    #[test]
    fn untouched_on_the_highway_and_on_gentle_curves() {
        assert_eq!(apply(0.05, 20., 1.2), 0.05);
        assert_eq!(apply(0.005, 5., 1.2), 0.005);
    }

    #[test]
    fn fades_with_speed_and_curvature() {
        let mid_speed = apply(0.05, (22. + 32.) / 2. / 3.6, 1.2);
        assert!((mid_speed - 0.055).abs() < 1e-9);
        let mid_curvature = apply(0.015, 5., 1.2);
        assert!((mid_curvature - 0.015 * 1.1).abs() < 1e-12);
    }

    #[test]
    fn capped_at_two_and_safe_with_nan() {
        assert!((apply(0.03, 5., 5.0) - 0.06).abs() < 1e-12);
        assert!(apply(f64::NAN, 5., 1.2).is_nan());
        for invalid in [f64::NAN, f64::INFINITY, f64::NEG_INFINITY, -1.] {
            assert_eq!(apply(0.03, invalid, 1.2), 0.03);
            assert_eq!(apply(-0.03, 5., invalid), -0.03);
        }
    }
}
