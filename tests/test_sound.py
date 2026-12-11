"""Unit tests for the typing sound (no Qt, no audio device needed)."""

import array
import os
import unittest

from layerhud import sound
from layerhud.sound import KeySounds, VoiceMixer, category, find_sample_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "assets", "typewriter.mp3")


def ramp(frames, start=0):
    """Stereo-interleaved int16 array of `frames` frames, distinct values."""
    return array.array("h", range(start * 1000, start * 1000 + frames * 2))


class CategoryTest(unittest.TestCase):
    def test_special_keys(self):
        self.assertEqual(category(0x2C), "space")
        self.assertEqual(category(0x28), "space")
        self.assertEqual(category(0x2A), "back")
        self.assertEqual(category(0x2B), "back")

    def test_modifiers(self):
        self.assertEqual(category(0xE0), "mod")
        self.assertEqual(category(0xE7), "mod")

    def test_normal_range_and_outsiders(self):
        self.assertEqual(category(0x04), "normal")
        self.assertEqual(category(0x73), "normal")
        self.assertIsNone(category(0x03))
        self.assertIsNone(category(0x74))
        self.assertIsNone(category(0xE8))


class MixerTest(unittest.TestCase):
    def test_empty_pull_is_silence(self):
        mixer = VoiceMixer()
        self.assertEqual(mixer.pull(8), bytes(16))

    def test_single_voice_passes_through_untouched(self):
        mixer = VoiceMixer()
        mixer.add(ramp(4), 1.0)                        # 8 samples
        self.assertEqual(mixer.pull(8), ramp(4).tobytes())
        self.assertEqual(mixer.pull(2), bytes(4))

    def test_voice_continues_across_pulls(self):
        mixer = VoiceMixer()
        samples = array.array("h", [10, 10, 20, 20, 30, 30])
        mixer.add(samples, 1.0)
        self.assertEqual(mixer.pull(2), array.array("h", [10, 10]).tobytes())
        self.assertEqual(mixer.pull(2), array.array("h", [20, 20]).tobytes())
        self.assertEqual(mixer.pull(3),
                         array.array("h", [30, 30, 0]).tobytes())

    def test_overlap_sums_and_clips(self):
        mixer = VoiceMixer()
        mixer.add(array.array("h", [20000, -20000, 0, 0]), 1.0)
        mixer.add(array.array("h", [20000, -20000, 0, 0]), 1.0)
        out = array.array("h")
        frombytes = mixer.pull(4)
        out.frombytes(frombytes)
        self.assertEqual(list(out), [32767, -32768, 0, 0])

    def test_gain_scales_the_voice(self):
        mixer = VoiceMixer()
        mixer.add(array.array("h", [100, 100, 100, 100]), 0.5)
        out = array.array("h")
        out.frombytes(mixer.pull(2))
        self.assertEqual(list(out), [50, 50])

    def test_cap_drops_the_oldest_voice(self):
        mixer = VoiceMixer(max_voices=2)
        mixer.add(array.array("h", [1] * 8), 1.0)
        mixer.add(array.array("h", [2] * 8), 1.0)
        out = array.array("h")
        out.frombytes(mixer.pull(4))                   # both overlap: 1+2
        self.assertEqual(list(out), [3, 3, 3, 3])
        mixer.add(array.array("h", [4] * 8), 1.0)      # cap: the 1s voice goes
        out = array.array("h")
        out.frombytes(mixer.pull(4))                   # 2+4
        self.assertEqual(list(out), [6, 6, 6, 6])
        out = array.array("h")
        out.frombytes(mixer.pull(4))                   # the 2s voice is over
        self.assertEqual(list(out), [4, 4, 4, 4])


class KeySoundsTest(unittest.TestCase):
    """Gating and variant bookkeeping with an injected clock and sample."""

    def setUp(self):
        if sound.miniaudio is None:
            self.skipTest("miniaudio not installed")
        self.now = 100.0

    def make(self, **kwargs):
        sounds = KeySounds(samples=ramp(80), clock=lambda: self.now,
                           enable_device=False, **kwargs)
        return sounds

    def test_sample_path_is_the_bundled_asset(self):
        path = find_sample_path()
        self.assertEqual(path, SAMPLE)
        self.assertTrue(os.path.isfile(path))

    def test_disabled_plays_nothing(self):
        sounds = self.make()
        self.assertFalse(sounds.available is None)
        sounds.play_keycode(0x04)
        self.assertEqual(sounds._mixer.voice_count, 0)

    def test_enable_without_sample_fails_with_a_reason(self):
        sounds = KeySounds(sample_path=os.path.join(ROOT, "no", "such.mp3"),
                           clock=lambda: self.now, enable_device=False)
        self.assertFalse(sounds.available)
        error = sounds.set_enabled(True)
        self.assertIsNotNone(error)
        self.assertFalse(sounds.enabled)

    def test_enabled_keypress_queues_one_voice(self):
        sounds = self.make()
        self.assertIsNone(sounds.set_enabled(True))
        sounds.play_keycode(0x04)                      # a normal key
        self.assertEqual(sounds._mixer.voice_count, 1)
        sounds.play_keycode(0xE0)                      # a modifier
        self.assertEqual(sounds._mixer.voice_count, 2)
        sounds.play_keycode(0x90)                      # outside the range
        self.assertEqual(sounds._mixer.voice_count, 2)
        self.assertEqual(len(sounds._variants["normal"]), sound.NORMAL_VARIANTS)

    def test_space_after_layer_key_is_suppressed_then_allowed(self):
        sounds = self.make()
        sounds.set_enabled(True)
        sounds.play_layer_key()
        self.assertEqual(sounds._mixer.voice_count, 1)
        self.now += sound.LAYER_DEDUP_S * 0.5
        sounds.play_keycode(0x2C)                      # the LT tap's space
        self.assertEqual(sounds._mixer.voice_count, 1)
        self.now += sound.LAYER_DEDUP_S * 2
        sounds.play_keycode(0x2C)                      # a genuine space
        self.assertEqual(sounds._mixer.voice_count, 2)

    def test_play_before_enable_is_a_no_op(self):
        sounds = self.make()
        sounds.play_layer_key()
        sounds.play_keycode(0x2C)
        self.assertEqual(sounds._mixer.voice_count, 0)

    def test_disable_stops_and_clears_the_switch(self):
        sounds = self.make()
        sounds.set_enabled(True)
        sounds.set_enabled(False)
        self.assertFalse(sounds.enabled)
        sounds.play_keycode(0x04)
        self.assertEqual(sounds._mixer.voice_count, 0)

    def test_volume_reaches_the_mixer(self):
        sounds = self.make()
        sounds.set_enabled(True)
        sounds.set_volume(0.0)
        sounds.play_keycode(0x04)
        self.assertEqual(sounds._mixer.pull(4000), bytes(8000))


if __name__ == "__main__":
    unittest.main()
