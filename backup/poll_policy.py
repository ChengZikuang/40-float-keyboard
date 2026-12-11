"""Gentle polling policy for the matrix loop.

Measured on the keyboard with tools/hid_stall_ab.py: a request that makes the
firmware read its matrix (VIA matrix state, Vial unlock poll) can freeze the
keyboard's main loop for about a second - the request is answered ~1 s late
and every request sent meanwhile is only processed after that. While it is
frozen the firmware neither scans the matrix nor reports key releases, and
Windows auto-repeats a key that is still down (500 ms by default): "press
once, get a string of characters". Non-matrix requests never do this.

Fast polling is what starts it. At 15 ms the keyboard froze every ~5 s; once
that has happened it keeps freezing every few seconds for any interval up to
60 ms, while 80 ms and above stayed quiet. The policy therefore:

- never speeds up while a key is held - a held key is exactly when a freeze
  hurts most;
- drops to the safe gear on the very first unanswered request, since a
  keyboard that has just frozen freezes again on the next fast request;
- after a silence stops sending entirely for a cooldown that doubles on
  consecutive failures, instead of retrying every 10 ms;
- counts silences in a sliding window and drops a gear when they cluster;
  after a calm stretch it climbs back one gear at a time.

Pure logic with an injectable clock, so it is unit-testable.
"""

import collections
import time


class PollPolicy:
    def __init__(self, clock=time.monotonic,
                 gear_ladder=(40, 80, 160, 320, 500),
                 hidden_ms=500,
                 cooldown_base_ms=1500, cooldown_max_ms=6000,
                 storm_window_s=30.0, storm_count=3, calm_after_s=60.0,
                 safe_gear=2):
        self.clock = clock
        self.gear_ladder = tuple(gear_ladder)
        self.hidden_ms = hidden_ms
        self.cooldown_base_ms = cooldown_base_ms
        self.cooldown_max_ms = cooldown_max_ms
        self.storm_window_s = storm_window_s
        self.storm_count = storm_count
        self.calm_after_s = calm_after_s
        self.safe_gear = min(safe_gear, len(self.gear_ladder) - 1)

        self.gear = 0                  # index into gear_ladder
        self.visible = True            # overlay enabled
        self._next_ok = 0.0            # no send before this time
        self._failures = 0             # consecutive failures
        self._silence_started = None   # first failure of the current burst
        self._last_silence_end = float("-inf")
        self.silences = collections.deque()   # end times of finished bursts
        self.last_silence_ms = 0       # duration of the last burst (diag)
        self.total_silences = 0

    # ------------------------------------------------------------ state
    def reset(self):
        self.gear = 0
        self._next_ok = 0.0
        self._failures = 0
        self._silence_started = None
        self._last_silence_end = float("-inf")
        self.silences.clear()
        self.last_silence_ms = 0
        self.total_silences = 0

    def set_visible(self, visible):
        self.visible = bool(visible)

    def gear_ms(self):
        return self.gear_ladder[self.gear]

    def interval_ms(self):
        """Delay between two polls in the current situation.

        The pace only ever comes from the gear: a held key does not speed
        it up, and a degraded ladder must not be overridden either.
        """
        base = self.gear_ms()
        if not self.visible:
            return max(base, self.hidden_ms)
        return base

    def wait_ms(self, now=None):
        """ms until the next request may be sent (0 = send now)."""
        now = self.clock() if now is None else now
        return max(0, int(round((self._next_ok - now) * 1000.0)))

    def silence_seconds(self, now=None):
        """How long the current silence has lasted; 0.0 when healthy."""
        if self._silence_started is None:
            return 0.0
        now = self.clock() if now is None else now
        return now - self._silence_started

    @property
    def failures(self):
        return self._failures

    # ------------------------------------------------------------ events
    def on_failure(self, now=None):
        """A poll got no (valid) reply: start/extend the cooldown."""
        now = self.clock() if now is None else now
        first = self._silence_started is None
        if first:
            self._silence_started = now
            # Right after a freeze the firmware freezes again on the next
            # fast request, so do not wait for a storm to count: slow down
            # to the safe gear at once.
            self.gear = max(self.gear, self.safe_gear)
        self._failures += 1
        cooldown = self.cooldown_base_ms * (2 ** (self._failures - 1))
        cooldown = min(cooldown, self.cooldown_max_ms)
        self._next_ok = now + cooldown / 1000.0
        return first

    def on_success(self, now=None):
        """A poll was answered: schedule the next poll, close the burst."""
        now = self.clock() if now is None else now
        if self._silence_started is not None:
            self.last_silence_ms = (now - self._silence_started) * 1000
            self.silences.append(now)
            self.total_silences += 1
            self._silence_started = None
            self._last_silence_end = now
            while self.silences and \
                    now - self.silences[0] > self.storm_window_s:
                self.silences.popleft()
            if len(self.silences) >= self.storm_count and \
                    self.gear < len(self.gear_ladder) - 1:
                self.gear += 1
        elif self._last_silence_end > float("-inf") and \
                now - self._last_silence_end >= self.calm_after_s and \
                self.gear > 0:
            self.gear -= 1
            self._last_silence_end = now   # one step per calm period
        self._failures = 0
        self._next_ok = now + self.interval_ms() / 1000.0

    def force_wait(self, ms, now=None):
        """Block sends for ms (used right after the keyboard was locked)."""
        now = self.clock() if now is None else now
        self._next_ok = now + ms / 1000.0
