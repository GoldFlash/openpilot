use std::time::Duration;

/// 지금까지 그린 화면의 수와 걸린 시간.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Stats {
    pub frames: u64,
    /// 카메라가 찍었는데 그리지 못하고 지나간 장면의 수
    pub dropped: u64,
    /// 화면에 50 ms 머물지 못한 장면의 수
    pub uneven: u64,
    /// 화면에 건 새 장면의 수와, 찍기 시작해서 걸기까지 걸린 시간
    scenes: u64,
    /// 받은 카메라 장면의 수. 화면을 돌려줄 때 로그로 남겨 영상만 검은 경우를 가른다
    pub camera_received: u64,
    /// 깔 영상이 없어 검게 그린 장면의 수
    pub video_none: u64,
    delay: Duration,
    total: Duration,
    longest: Duration,
}

impl Stats {
    pub fn add(&mut self, spent: Duration) {
        self.frames += 1;
        self.total += spent;
        self.longest = self.longest.max(spent);
    }

    pub fn shown(&mut self, delay: Duration) {
        self.scenes += 1;
        self.delay += delay;
    }

    pub fn delay_ms(&self) -> f32 {
        self.delay.as_secs_f32() * 1000.0 / self.scenes.max(1) as f32
    }

    pub fn average_ms(&self) -> f32 {
        self.total.as_secs_f32() * 1000.0 / self.frames.max(1) as f32
    }

    pub fn longest_ms(&self) -> f32 {
        self.longest.as_secs_f32() * 1000.0
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn averages_over_the_frames_drawn() {
        let mut stats = Stats::default();
        assert_eq!(stats.average_ms(), 0.0);
        stats.add(Duration::from_millis(4));
        stats.add(Duration::from_millis(8));
        assert!((stats.average_ms() - 6.0).abs() < 1e-3 && (stats.longest_ms() - 8.0).abs() < 1e-3);
        stats.shown(Duration::from_millis(30));
        stats.shown(Duration::from_millis(40));
        assert!((stats.delay_ms() - 35.0).abs() < 1e-3);
        // 카메라 수신·영상 없음 카운터는 평균 계산에 섞이지 않는다.
        stats.camera_received += 3;
        stats.video_none += 1;
        assert_eq!((stats.camera_received, stats.video_none), (3, 1));
        assert!((stats.average_ms() - 6.0).abs() < 1e-3);
    }
}
