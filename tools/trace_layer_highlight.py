"""Live trace of the layer-highlight pipeline on the real keyboard.

    python tools/trace_layer_highlight.py [--seconds 45] [--interval 40]
                                          [--json backup.json]

Runs the same matrix loop as device_worker (one matrix request every
--interval ms, nothing else) and prints, with millisecond timestamps:

  PRESS/RELEASE  every physical matrix change the polls observed
  VISUAL         every overlay update (layer, pressed set) the program
                 would make

Stop LayerHUD first: two pollers on the same keyboard confuse each other.
The keyboard must be unlocked in Vial beforehand - this tool, like the
program, never starts an unlock.
"""

import argparse
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from layerhud.keymap import Keymap            # noqa: E402
from layerhud.layer_engine import LayerEngine  # noqa: E402
from layerhud.vial_device import (DeviceError,  # noqa: E402
                                  VialProtocol, enumerate_vial_paths)


def stamp():
    now = time.time()
    ms = (now - int(now)) * 1000.0
    return time.strftime("%H:%M:%S") + ".%03d" % int(ms)


def keyname(engine, row, col):
    key = engine.resolve(row, col)
    return key.code if key is not None and key.valid else "?"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=45.0)
    ap.add_argument("--interval", type=float, default=40.0,
                    help="ms between two matrix requests (the program's default is 40)")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    keymap = None
    if args.json:
        import json
        with open(args.json, encoding="utf-8") as f:
            keymap = Keymap.from_backup(json.load(f))
    if keymap is None:
        print("no --json backup given", file=sys.stderr)
        return 1

    import hid
    proto = None
    for info in enumerate_vial_paths():
        dev = hid.device()
        try:
            dev.open_path(info["path"])
        except OSError as e:
            print(stamp(), "open failed:", e)
            continue
        candidate = VialProtocol(dev)
        try:
            _, uid = candidate.get_keyboard_id(retries=1)
        except (DeviceError, OSError):
            dev.close()
            continue
        if uid == keymap.uid:
            proto = candidate
            print(stamp(), "opened", info.get("product_string"),
                  "uid=%#x" % uid)
            break
        dev.close()
    if proto is None:
        print(stamp(), "keyboard not found (wrong uid or not connected)")
        return 1

    try:
        unlocked, in_progress, keys = proto.get_unlock_status(retries=1)
        print(stamp(), "unlock status: unlocked={} in_progress={}".format(
            unlocked, in_progress))
        if not unlocked:
            if in_progress:
                print(stamp(), "STUCK in 'unlock in progress' - power-cycle "
                      "the keyboard, then unlock it in Vial")
            else:
                print(stamp(), "LOCKED (keys {}) - unlock it in Vial first; "
                      "while locked the matrix reads as idle".format(keys))
            return 1
    except (DeviceError, OSError) as e:
        print(stamp(), "unlock status failed:", repr(e))
        return 1

    engine = LayerEngine(keymap)
    interval = max(5.0, args.interval) / 1000.0
    prev_rows = None
    last_sig = None
    silent_since = None
    polls = misses = 0
    next_poll = time.monotonic()
    end = next_poll + args.seconds
    print(stamp(), "tracing for {:.0f} s, one request every {:.0f} ms - hold "
          "the layer key, then press keys on that layer".format(
              args.seconds, interval * 1000))
    while time.monotonic() < end:
        now = time.monotonic()
        if now < next_poll:
            time.sleep(next_poll - now)
            continue
        next_poll = now + interval
        try:
            rows = proto.get_matrix_state(keymap.rows, keymap.cols)
        except (DeviceError, OSError) as e:
            misses += 1
            if silent_since is None:
                silent_since = time.monotonic()
                print(stamp(), "NO REPLY ({!r}); asking again at the same "
                      "pace".format(e))
            continue
        now = time.monotonic()
        if silent_since is not None:
            print(stamp(), "answering again after {:.0f} ms - presses and "
                  "releases in between were not seen".format(
                      (now - silent_since) * 1000))
            silent_since = None
        polls += 1
        if prev_rows is not None:
            cols = keymap.cols
            for r, (cur, old) in enumerate(zip(rows, prev_rows)):
                if cur == old:
                    continue
                for c in range(cols):
                    bit = 1 << c
                    if not ((cur ^ old) & bit):
                        continue
                    down = bool(cur & bit)
                    if down:
                        engine.on_press(r, c)
                    else:
                        engine.on_release(r, c)
                    print(stamp(), "PRESS  " if down else "RELEASE",
                          "[{},{}] {}".format(r, c, keyname(engine, r, c)))
            engine.process()
        prev_rows = rows
        sig = engine.changed_signature()
        if sig != last_sig:
            layer = sig[0]
            pressed = ", ".join("[{},{}]".format(*p) for p in sorted(sig[2]))
            print(stamp(), "VISUAL layer={} pressed=({}) sources={}".format(
                layer, pressed or "-",
                "+".join(engine.layer_sources(layer)) or "default"))
            last_sig = sig
    print(stamp(), "done. replies={} failed requests={}".format(polls, misses))
    return 0


if __name__ == "__main__":
    sys.exit(main())
