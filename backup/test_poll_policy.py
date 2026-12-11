"""PollPolicy: pacing, cooldown back-off, storm detection, calm recovery."""

import unittest

from layerhud.poll_policy import PollPolicy


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def make_policy(**kw):
    clock = FakeClock()
    policy = PollPolicy(clock=clock, **kw)
    return policy, clock


class TestPacing(unittest.TestCase):
    def test_idle_interval_comes_from_the_fastest_gear(self):
        policy, _ = make_policy()
        policy.on_success()
        self.assertEqual(policy.wait_ms(), 40)

    def test_pace_never_drops_below_the_gear(self):
        """Regression: while a key was held the polls ran every 15 ms. On
        the keyboard that freezes the firmware for ~1 s every few seconds
        (tools/hid_stall_ab.py) and Windows auto-repeats the very key that
        is being held. The pace now comes from the gear and nothing else."""
        policy, clock = make_policy()
        floor = policy.gear_ladder[0]
        for step in range(200):            # steady typing: quick successes
            policy.on_success()
            self.assertGreaterEqual(policy.interval_ms(), floor)
            clock.advance(policy.wait_ms() / 1000.0 + 0.001)

    def test_hidden_overlay_polls_slowly(self):
        policy, _ = make_policy()
        policy.set_visible(False)
        policy.on_success()
        self.assertEqual(policy.wait_ms(), 500)


class TestCooldown(unittest.TestCase):
    def test_failure_starts_a_cooldown_that_doubles(self):
        policy, clock = make_policy()
        policy.on_success()
        clock.advance(1.0)
        self.assertTrue(policy.on_failure())
        self.assertEqual(policy.wait_ms(), 1500)
        clock.advance(1.6)
        self.assertFalse(policy.on_failure())
        self.assertEqual(policy.wait_ms(), 3000)
        clock.advance(3.1)
        policy.on_failure()
        self.assertEqual(policy.wait_ms(), 6000)
        clock.advance(6.1)
        policy.on_failure()
        self.assertEqual(policy.wait_ms(), 6000)      # capped

    def test_success_ends_the_silence_and_reschedules(self):
        policy, clock = make_policy()
        policy.on_success()
        clock.advance(0.5)
        policy.on_failure()
        clock.advance(1.6)
        policy.on_failure()
        self.assertAlmostEqual(policy.silence_seconds(), 1.6)
        clock.advance(2.0)
        policy.on_success()
        self.assertEqual(policy.silence_seconds(), 0.0)
        self.assertAlmostEqual(policy.last_silence_ms, 3600.0)
        self.assertEqual(policy.wait_ms(), 160)     # the safe gear, not 40

    def test_silence_overrun_is_detectable_for_reconnect(self):
        policy, clock = make_policy()
        policy.on_failure()
        clock.advance(3.5)
        self.assertGreater(policy.silence_seconds(), 3.0)


class TestGears(unittest.TestCase):
    def test_first_silence_drops_to_the_safe_gear_at_once(self):
        """A firmware that has just frozen freezes again on the next fast
        request, so the first silence must not wait for a storm to count."""
        policy, clock = make_policy()
        policy.on_success()
        clock.advance(0.041)
        self.assertTrue(policy.on_failure())
        self.assertEqual(policy.gear, 2)
        self.assertEqual(policy.gear_ms(), 160)
        clock.advance(1.6)
        policy.on_success()                       # recovered: stays slow
        self.assertEqual(policy.gear, 2)
        self.assertEqual(policy.wait_ms(), 160)

    def test_three_silences_in_a_window_drop_another_gear(self):
        policy, clock = make_policy()
        for _ in range(3):
            policy.on_failure()
            clock.advance(2.0)                # each burst lasts 2 s
            policy.on_success()
        self.assertEqual(policy.gear, 3)      # safe gear, then one more
        self.assertEqual(policy.gear_ms(), 320)

    def test_gear_does_not_exceed_the_ladder(self):
        policy, clock = make_policy()
        for _ in range(10):
            policy.on_failure()
            clock.advance(1.0)
            policy.on_success()
        self.assertEqual(policy.gear, len(policy.gear_ladder) - 1)

    def test_quiet_period_climbs_back_one_gear_at_a_time(self):
        policy, clock = make_policy()
        policy.on_failure()
        clock.advance(1.5)
        policy.on_success()
        self.assertEqual(policy.gear, 2)
        for expected in (1, 0):
            clock.advance(61.0)
            policy.on_success()
            self.assertEqual(policy.gear, expected)

    def test_reset_clears_everything(self):
        policy, _ = make_policy()
        policy.on_failure()
        policy.gear = 2
        policy.reset()
        self.assertEqual(policy.gear, 0)
        self.assertEqual(policy.failures, 0)
        self.assertEqual(policy.silence_seconds(), 0.0)
        policy.on_success()
        self.assertEqual(policy.total_silences, 0)


class TestForceWait(unittest.TestCase):
    def test_force_wait_blocks_sends(self):
        policy, clock = make_policy()
        policy.force_wait(500)
        self.assertGreaterEqual(policy.wait_ms(), 490)
        clock.advance(0.6)
        self.assertEqual(policy.wait_ms(), 0)


if __name__ == "__main__":
    unittest.main()
