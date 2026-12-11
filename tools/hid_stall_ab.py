"""A/B test of raw-HID commands: which ones make the keyboard stall.

    python -I tools/hid_stall_ab.py --plan ustatus:40:60,matrix:40:60

Each phase is "command:interval_ms:seconds" (interval 0 = send nothing):

  ustatus  vial_get_unlock_status - answers from three state bytes
  matrix   id_switch_matrix_state - makes the firmware read its matrix
  uptime   id_uptime              - timer value, no matrix access
  kid      vial_get_keyboard_id   - fixed bytes, no matrix access

Unlock the keyboard in Vial first: `matrix` only reads something while it
is unlocked, and this tool never starts an unlock itself (an unlock that is
started and not finished leaves the keyboard in a state Vial's GUI refuses).
An MCU reset is reported whenever the uptime jumps or the unlock-in-progress
flag clears by itself.

Every transaction is timed: how long the write blocked, how long the reply
took, and after a timeout a read-only listen tells whether the reply turns
up late. Nothing here is sent more often than the interval asks for, and a
timeout is always followed by a 1.5 s pause, like device_worker does.
Stop LayerHUD first: two pollers confuse each other.
"""

import argparse
import os
import struct
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from layerhud.vial_device import (MSG_LEN, DeviceError, VialProtocol,  # noqa: E402
                                  enumerate_vial_paths)


def _flags(d):
    """Reply shape of the unlock status: two 0/1 flags, then data."""
    return d[0] in (0, 1) and d[1] in (0, 1)


CMDS = {
    "ustatus": (struct.pack("<BB", 0xFE, 0x05), _flags),
    "matrix": (struct.pack("<BB", 0x02, 0x03), lambda d: d[:2] == b"\x02\x03"),
    "uptime": (struct.pack("<BB", 0x02, 0x01), lambda d: d[:2] == b"\x02\x01"),
    "kid": (struct.pack("<BB", 0xFE, 0x00), lambda d: d[0] <= 0x20),
}
PAUSE_MS = 1500
RETRY = False             # --retry: re-send at once after a timeout
NOTE = {"matrix": "makes the firmware read its matrix"}

_lock = threading.Lock()
_boot = [None]            # MCU boot time (epoch s) implied by the last uptime
_in_progress = [None]     # unlock_in_progress as last seen


def _watch(name, data):
    """Notice an MCU reset from inside any phase: the uptime jumps, or the
    unlock-in-progress flag clears without an unlock."""
    if name == "uptime" and data is not None:
        boot = time.time() - int.from_bytes(data[2:6], "big") / 1000.0
        if _boot[0] is not None and abs(boot - _boot[0]) > 2.0:
            say("    !!! uptime jumped: the MCU REBOOTED (boot %s -> %s)" % (
                time.strftime("%H:%M:%S", time.localtime(_boot[0])),
                time.strftime("%H:%M:%S", time.localtime(boot))))
        _boot[0] = boot
    elif name == "ustatus" and data is not None:
        if _in_progress[0] == 1 and data[1] == 0 and data[0] == 0:
            say("    !!! unlock_in_progress went 1 -> 0 without an unlock: "
                "the MCU REBOOTED")
        _in_progress[0] = data[1]


def say(text):
    with _lock:
        print(time.strftime("%H:%M:%S"), text, flush=True)


def open_keyboard():
    import hid
    for info in enumerate_vial_paths():
        if not str(info.get("serial_number", "")).startswith("vial:"):
            continue                          # the 2.4G dongle
        dev = hid.device()
        try:
            dev.open_path(info["path"])
            proto = VialProtocol(dev)
            proto.get_keyboard_id(retries=0)
            return proto
        except (DeviceError, OSError, KeyError):
            try:
                dev.close()
            except Exception:  # noqa: BLE001
                pass
    return None


def transaction(proto, msg, expect, timeout_ms):
    """(kind, write_ms, reply_ms, data). reply_ms counts from the write."""
    proto.drain()
    t0 = time.perf_counter()
    try:
        n = proto.dev.write(b"\x00" + msg + b"\x00" * (MSG_LEN - len(msg)))
    except OSError as e:
        return "write-failed", (time.perf_counter() - t0) * 1000, 0.0, repr(e)
    if n != MSG_LEN + 1:                   # hidapi returned without writing
        return "write-failed", (time.perf_counter() - t0) * 1000, 0.0, \
            "hid_write returned %r, hid error %r" % (n, proto.dev.error())
    t1 = time.perf_counter()
    try:
        data = proto._read_reply(timeout_ms, expect)
    except DeviceError as e:
        return "read-failed", (t1 - t0) * 1000, (time.perf_counter() - t1) * 1000, repr(e)
    t2 = time.perf_counter()
    if data is None:
        return "timeout", (t1 - t0) * 1000, (t2 - t1) * 1000, None
    return "ok", (t1 - t0) * 1000, (t2 - t0) * 1000, bytes(data)


def listen(proto, seconds):
    """Read only: (delay_s, first bytes) of a late reply, else None."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            proto.dev.set_nonblocking(1)
            data = proto.dev.read(MSG_LEN)
        except OSError:
            return None
        finally:
            try:
                proto.dev.set_nonblocking(0)
            except OSError:
                pass
        if data:
            return seconds - (end - time.time()), bytes(data[:4])
        time.sleep(0.004)
    return None


def run_phase(proto, name, interval_ms, seconds):
    msg, expect = CMDS[name]
    stat = {"name": name, "interval": interval_ms, "ok": 0, "timeouts": 0,
            "writes": [], "replies": [], "late": [], "blocks": [],
            "frozen": [], "twice": 0}
    say("--- %s every %d ms for %.0f s%s" % (
        name, interval_ms, seconds, " (%s)" % NOTE[name] if name in NOTE else ""))
    end = time.monotonic() + seconds
    next_send = pause_until = 0.0
    last_ok = None
    while time.monotonic() < end:
        now = time.monotonic()
        if now < max(next_send, pause_until):
            time.sleep(0.002)
            continue
        kind, write_ms, reply_ms, data = transaction(proto, msg, expect, 150)
        if kind == "ok":
            stat["ok"] += 1
            _watch(name, data)
            stat["writes"].append(write_ms)
            stat["replies"].append(reply_ms)
            if write_ms > 50:
                stat["blocks"].append(write_ms)
                say("    write blocked %.0f ms" % write_ms)
            last_ok = time.time()
            next_send = time.monotonic() + interval_ms / 1000.0
        else:
            stat["timeouts"] += 1
            say("    %s: write %.0f ms, then no reply in 150 ms%s%s" % (
                kind.upper(), write_ms,
                "" if last_ok is None else
                " (%.0f ms after the previous good reply)" % ((time.time() - last_ok) * 1000),
                "" if kind == "timeout" else "  (%s)" % extra))
            if RETRY and kind == "timeout":
                # Sent at once, so the firmware had no time to recover: a
                # blocked write means it was not even reading the endpoint.
                kind2, write2, reply2, detail2 = transaction(proto, msg, expect, 1500)
                if kind2 == "ok":
                    say("    immediate retry: write blocked %.0f ms, reply after "
                        "a further %.0f ms" % (write2, reply2 - write2))
                    if write2 > 50:
                        stat["frozen"].append(write2)
                else:
                    say("    immediate retry failed too: %s after %.0f ms: %s" % (
                        kind2.upper(), write2, detail2))
                    stat["frozen"].append(1500.0)
                if listen(proto, 0.3):
                    stat["twice"] += 1
                    say("    a second reply followed: the first request was "
                        "processed late")
            else:
                late = listen(proto, PAUSE_MS / 1000.0)
                if late:
                    stat["late"].append(late[0])
                    say("    late reply after %.0f ms: %s" % (late[0] * 1000, late[1].hex(" ")))
                else:
                    say("    that request was never answered")
            pause_until = time.monotonic() + 0.2
            if kind == "write-failed":
                say("    the handle is dead - the keyboard left the USB bus "
                    "(MCU reset?) - stopping")
                stat["dead"] = True
                break
    return stat, data


def report(stat, last_reply):
    w = sorted(stat["writes"])
    r = sorted(stat["replies"])
    def mid(values):
        return values[len(values) // 2] if values else 0.0
    print("%-8s %4d ms: replies=%-5d timeouts=%-3d write ms median=%.1f max=%.1f | "
          "reply ms median=%.1f max=%.1f | late replies=%s%s" % (
              stat["name"], stat["interval"], stat["ok"], stat["timeouts"],
              mid(w), w[-1] if w else 0, mid(r), r[-1] if r else 0,
              ["%.0f" % (d * 1000) for d in stat["late"]],
              "" if stat["blocks"] else " | blocked writes=%s" %
              ["%.0f" % b for b in stat["blocks"]]), flush=True)
    if stat["frozen"]:
        print("         retry after the timeout: firmware unreadable for a "
              "further %s ms (the first request was processed late in %d of %d "
              "cases)" % (["%.0f" % f for f in stat["frozen"]],
                          stat["twice"], len(stat["frozen"])))
    if last_reply is not None and stat["name"] == "ustatus":
        print("         last reply: unlocked=%d unlock_in_progress=%d" % (
            last_reply[0], last_reply[1]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--retry", action="store_true",
                    help="re-send at once after a timeout instead of pausing: "
                         "tells a frozen firmware from a dropped request")
    args = ap.parse_args()
    global RETRY
    RETRY = args.retry
    plan = []
    for token in args.plan.split(","):
        name, interval_ms, seconds = token.split(":")
        if name not in CMDS:
            sys.exit("unknown command %r (choose from %s)" % (name, ", ".join(CMDS)))
        plan.append((name, int(interval_ms), float(seconds)))
    proto = open_keyboard()
    if proto is None:
        sys.exit("keyboard not found")
    say("opened the keyboard")
    try:
        unlocked, in_progress, _ = proto.get_unlock_status(retries=0)
        say("unlocked=%r unlock_in_progress=%r" % (unlocked, in_progress))
        if not unlocked and any(name == "matrix" for name, _, _ in plan):
            say("the keyboard is locked: 'matrix' phases will read as idle."
                " Unlock it in Vial first - this tool does not unlock%s"
                % (" (it is stuck in 'unlock in progress': power-cycle it)"
                   if in_progress else ""))
        results = []
        _in_progress[0] = int(in_progress)
        for name, interval_ms, seconds in plan:
            if interval_ms <= 0:
                say("--- %s: sending nothing for %.0f s" % (name, seconds))
                time.sleep(seconds)
                continue
            stat, last = run_phase(proto, name, interval_ms, seconds)
            results.append(stat)
            report(stat, last)
            if stat.get("dead"):
                break
        print("\n==== summary ====")
        for stat in results:
            report(stat, None)
    finally:
        try:
            proto.dev.close()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
