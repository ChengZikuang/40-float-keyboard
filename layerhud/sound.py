"""Optional per-keystroke typing sound (off by default).

Plays a short one-shot strike sample on every keypress. The sample is
assets/typewriter.mp3, pre-rendered at startup-on-enable into a small set of
pitch/level variants so rapid typing does not sound like a machine gun
(single-sample repetition is instantly audible):

- normal keys: 10 variants, pitch +-2.5%, level +-1.5 dB
- space / enter: pitch x0.90, -1 dB (four micro-variants)
- backspace / tab: pitch x0.97, -1 dB
- modifiers (0xE0-0xE7): pitch x0.94, -2 dB
- layer keys (MO/LT/TG, which produce no USB event): the space variant,
  triggered from the matrix-poll visual edge

A quick LT tap (e.g. LT2(KC_SPACE)) makes the firmware send a space ~tap
duration after the layer key edge already sounded; that space is suppressed
within LAYER_DEDUP_S of a layer sound.

Playback uses miniaudio (PyPI "miniaudio", MIT) with a pull-model mixer:
a tiny lock-guarded voice list; the device callback thread pulls exact-size
chunks and sums overlapping voices with clipping. Triggers (the Qt main
thread) only append. At most MAX_VOICES play at once; the oldest is dropped.

Everything degrades silently: no miniaudio, no sample file or no output
device leaves the app exactly as it was, minus the sound.
"""

import array
import os
import random
import sys
import threading
import time

try:
    import miniaudio
except ImportError as _import_error:      # optional feature, never a hard dep
    miniaudio = None
    IMPORT_ERROR = f"miniaudio import failed: {_import_error}"
else:
    IMPORT_ERROR = ""

SAMPLE_FILE = "typewriter.mp3"
RATE = 44100
NCHANNELS = 2
BUFFERSIZE_MS = 30        # device callback period: latency vs underrun risk

BASE_PEAK = 16384         # normalise the sample peak to -6 dBFS
NORMAL_VARIANTS = 10      # round-robin pool for ordinary keys
SPECIAL_VARIANTS = 4      # micro-variants so repeated space still varies
# category -> (min, max) pitch factor; baked in by fake-source-rate resampling
PITCH = {"normal": (0.975, 1.025), "space": (0.895, 0.905),
         "back": (0.965, 0.975), "mod": (0.935, 0.945)}
# category -> level in dB (normal jitters +-GAIN, the others are attenuated
# by -GAIN, both with +-0.4 dB of jitter)
GAIN_DB = {"normal": 1.5, "space": 1.0, "back": 1.0, "mod": 2.0}

KC_ENTER = 0x28
KC_BKSP = 0x2A
KC_TAB = 0x2B
KC_SPACE = 0x2C
KC_MOD_LO = 0xE0
KC_MOD_HI = 0xE7

MAX_VOICES = 6
LAYER_DEDUP_S = 0.2       # suppress the LT tap's space this long after a layer sound


def find_sample_path():
    """Path of the bundled sample: PyInstaller _MEIPASS when frozen, else
    the repo's assets/ directory (same layout as app._default_sample)."""
    if getattr(sys, "frozen", False):
        cand = os.path.join(getattr(sys, "_MEIPASS", ""), "assets", SAMPLE_FILE)
        if os.path.isfile(cand):
            return cand
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cand = os.path.join(root, "assets", SAMPLE_FILE)
    return cand if os.path.isfile(cand) else ""


def category(kc):
    """Sound category for a QMK basic keycode (HID usage), or None."""
    if KC_MOD_LO <= kc <= KC_MOD_HI:
        return "mod"
    if kc in (KC_SPACE, KC_ENTER):
        return "space"
    if kc in (KC_BKSP, KC_TAB):
        return "back"
    if 0x04 <= kc <= 0x73:
        return "normal"
    return None


def _clamp(v):
    if v > 32767:
        return 32767
    if v < -32768:
        return -32768
    return v


def _normalize(samples):
    """Scale the sample so its peak sits at BASE_PEAK (-6 dBFS): the mp3's
    own level is unknown, and hot mixes of overlapping voices clip."""
    peak = max(abs(min(samples)), abs(max(samples)))
    if peak <= 0:
        return samples
    factor = BASE_PEAK / peak
    if 0.98 <= factor <= 1.02:
        return samples
    return array.array("h", [_clamp(int(s * factor)) for s in samples])


def _resample_pitch(samples, pitch):
    """Pitch-shift by resampling with a fake source rate: declaring the data
    as RATE*pitch and converting up to RATE stretches time by 1/pitch."""
    fake = max(1, int(round(RATE * pitch)))
    raw = miniaudio.convert_frames(
        miniaudio.SampleFormat.SIGNED16, NCHANNELS, fake, samples.tobytes(),
        miniaudio.SampleFormat.SIGNED16, NCHANNELS, RATE)
    return array.array("h", raw)


def _apply_gain_db(samples, gain_db):
    gain = 10 ** (gain_db / 20.0)
    return array.array("h", [_clamp(int(s * gain)) for s in samples])


def _render_variants(samples):
    """{category: [array('h'), ...]} of pre-rendered one-shot voices."""
    variants = {}
    for cat, (lo, hi) in PITCH.items():
        count = NORMAL_VARIANTS if cat == "normal" else SPECIAL_VARIANTS
        base_gain = GAIN_DB[cat]
        pool = []
        for _ in range(count):
            pitched = _resample_pitch(samples, random.uniform(lo, hi))
            jitter = random.uniform(-base_gain, base_gain) \
                if cat == "normal" else random.uniform(-0.4, 0.4) - base_gain
            pool.append(_apply_gain_db(pitched, jitter))
        variants[cat] = pool
    return variants


class VoiceMixer:
    """Pull-model int16 stereo mixer, safe for one producer one consumer.

    Voices are (samples, offset, gain) triples; pull() sums whatever falls
    into the requested window and advances offsets. Pure-python per-sample
    mixing only happens on overlap; a single gain-1.0 voice is a bytes slice.
    """

    def __init__(self, max_voices=MAX_VOICES):
        self._lock = threading.Lock()
        self._voices = []         # list used as a queue: index 0 is oldest
        self._max = max(1, int(max_voices))

    @property
    def voice_count(self):
        with self._lock:
            return len(self._voices)

    def add(self, samples, gain=1.0):
        """Queue one voice; at the cap the oldest unplayed voice is dropped."""
        if not samples:
            return
        with self._lock:
            if len(self._voices) >= self._max:
                self._voices.pop(0)
            self._voices.append((samples, 0, float(gain)))

    def pull(self, count):
        """Exactly `count` samples (frames*nchannels) as s16le bytes.

        Every queued voice sounds from the current window boundary on:
        voices triggered within the same callback period overlap, so all of
        them mix into this window at their own offsets simultaneously.
        """
        with self._lock:
            if not self._voices:
                return bytes(2 * count)
            if len(self._voices) == 1 and self._voices[0][2] == 1.0:
                samples, off, _ = self._voices[0]
                take = min(len(samples) - off, count)
                data = samples[off:off + take].tobytes()
                off += take
                if off >= len(samples):
                    self._voices.pop(0)
                else:
                    self._voices[0] = (samples, off, 1.0)
                return data + bytes(2 * (count - take))
            out = array.array("h", bytes(2 * count))
            kept = []
            while self._voices:
                samples, off, gain = self._voices.pop(0)
                take = min(len(samples) - off, count)
                for i in range(take):
                    v = int(out[i] + samples[off + i] * gain)
                    out[i] = v if -32768 <= v <= 32767 \
                        else (32767 if v > 32767 else -32768)
                off += take
                if off < len(samples):
                    kept.append((samples, off, gain))
            self._voices = kept
            return out.tobytes()


class KeySounds:
    """Trigger surface for the app: enable/disable, volume, play calls.

    All play methods are no-ops until enabled. set_enabled returns an error
    string on failure (no decoder / no sample / no output device) so the
    caller can surface one tray hint and switch the toggle back off.
    """

    def __init__(self, sample_path=None, samples=None, clock=time.monotonic,
                 enable_device=True):
        self._clock = clock
        self._enable_device = enable_device
        self._enabled = False
        self._volume = 1.0
        self._device = None
        self._gen = None
        self._mixer = VoiceMixer(MAX_VOICES)
        self._base = None        # normalized stereo s16 array('h')
        self._variants = None
        self._load_error = None  # why the sample is unusable, for the hint
        self._last_layer = -1e9  # monotonic time of the last layer-key sound
        if samples is not None:
            self._base = _normalize(array.array("h", samples))
        elif miniaudio is not None:
            path = sample_path or find_sample_path()
            if path and os.path.isfile(path):
                try:
                    decoded = miniaudio.decode_file(path)
                    self._base = _normalize(decoded.samples)
                except Exception as e:
                    self._load_error = f"decode failed: {e}"
            else:
                self._load_error = f"sample not found: {path or SAMPLE_FILE}"
        else:
            self._load_error = IMPORT_ERROR

    @property
    def available(self):
        return self._base is not None

    @property
    def enabled(self):
        return self._enabled

    def set_enabled(self, on):
        """True to start; returns None on success, else the reason."""
        if not bool(on):
            self._enabled = False
            self._stop_device()
            return None
        if self._base is None:
            reason = self._load_error or "no audio decoder or sample"
            return f"audio load failed: {reason}"
        if self._variants is None:
            try:
                self._variants = _render_variants(self._base)
            except Exception as e:
                self._base = None
                return f"variant render failed: {e}"
        self._enabled = True
        if self._enable_device and self._device is None:
            error = self._start_device()
            if error is not None:
                self._enabled = False
                return error
        return None

    def set_volume(self, volume):
        self._volume = max(0.0, min(2.0, float(volume)))

    def play_keycode(self, kc):
        """A key Windows received (passive listener, press events only)."""
        if not self._enabled or self._variants is None:
            return
        cat = category(kc)
        if cat is None:
            return
        # a quick LT tap makes the firmware send its tap keycode right after
        # the layer key edge sounded; one strike per physical press, not two
        if kc == KC_SPACE and self._clock() - self._last_layer < LAYER_DEDUP_S:
            return
        self._mixer.add(random.choice(self._variants[cat]), self._volume)

    def play_layer_key(self):
        """A layer key edge from the matrix polls (no USB event exists)."""
        if not self._enabled or self._variants is None:
            return
        self._last_layer = self._clock()
        self._mixer.add(random.choice(self._variants["space"]), self._volume)

    def close(self):
        self._enabled = False
        self._stop_device()

    # ------------------------------------------------------------- device
    def _start_device(self):
        try:
            device = miniaudio.PlaybackDevice(buffersize_msec=BUFFERSIZE_MS)
            gen = self._playback_gen()
            gen.send(None)                # prime: start() sends frame counts
            device.start(gen)
            self._device = device
            self._gen = gen
            return None
        except Exception as e:
            self._device = None
            self._gen = None
            return str(e) or e.__class__.__name__

    def _stop_device(self):
        device, self._device = self._device, None
        self._gen = None
        if device is not None:
            for stop in (device.stop, device.close):
                try:
                    stop()
                except Exception:
                    pass

    def _playback_gen(self):
        required = yield b""
        while True:
            try:
                data = self._mixer.pull(required * NCHANNELS)
            except Exception:         # never let the audio thread die
                data = bytes(2 * required * NCHANNELS)
            required = yield data
