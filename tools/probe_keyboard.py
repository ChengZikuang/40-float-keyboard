"""Diagnostic probe: dump what the keyboard itself reports.

    python tools/probe_keyboard.py [--seconds 10] [--json backup.json]

Prints every Vial raw-HID device it finds, the live keymap stored in the
keyboard (VIA per-key keycode queries, no unlock needed), the unlock state,
and then polls the physical matrix for --seconds, logging every key
transition as (row, col) plus round-trip timing. Stop LayerHUD first: two
pollers on the same keyboard confuse each other.
"""

import argparse
import json
import os
import struct
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from layerhud import qmk_codes
from layerhud.vial_device import VialProtocol, enumerate_vial_paths

CMD_VIA_GET_KEYCODE = 0x04


def kc_name(kc):
    return qmk_codes.to_vial_string(kc)


def xact(proto, msg, timeout_ms=500):
    """Send and return (reply, elapsed_ms) or (None, elapsed) on timeout."""
    t0 = time.perf_counter()
    try:
        data = proto.send_recv(msg, timeout_ms=timeout_ms, retries=1)
    except Exception as e:  # noqa: BLE001 - diagnostic tool
        return None, (time.perf_counter() - t0) * 1000.0, repr(e)
    return data, (time.perf_counter() - t0) * 1000.0, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    import hid

    backup_uid = 0
    if args.json:
        with open(args.json, encoding="utf-8") as f:
            backup_uid = json.load(f).get("uid", 0)

    for info in enumerate_vial_paths():
        print("=" * 70)
        print("device:", info.get("product_string"), "| serial:",
              info.get("serial_number"), "| vid:pid = {:04X}:{:04X}".format(
                  info["vendor_id"], info["product_id"]))
        dev = hid.device()
        try:
            dev.open_path(info["path"])
        except OSError as e:
            print("  open failed:", e)
            continue
        proto = VialProtocol(dev)
        try:
            data, ms, err = xact(proto, struct.pack("<BB", 0xFE, 0x00))
            if data is None:
                print("  no reply to get_keyboard_id:", err)
                continue
            vial_proto, uid = struct.unpack("<IQ", data[0:12])
            print("  vial_protocol={} uid={} ({:#x}) backup_match={}".format(
                vial_proto, uid, uid, uid == backup_uid))

            data, _, _ = xact(proto, struct.pack("<BB", 0xFE, 0x05))
            if data:
                print("  unlock: unlocked={} in_progress={}".format(
                    data[0], data[1]))
            data, _, _ = xact(proto, struct.pack("<BB", 0x02, 0x02))
            if data:
                print("  layout_options:", struct.unpack(">I", data[2:6])[0])

            # live keymap via per-key queries: reply = [cmd, layer, row, col,
            # kc_hi, kc_lo]
            data, _, _ = xact(proto, struct.pack("<B", 0x11))
            layers = data[1] if data else 6
            rows, cols = 4, 12
            try:
                definition = proto.get_definition()
                matrix = definition.get("matrix") or {}
                rows = int(matrix.get("rows", rows))
                cols = int(matrix.get("cols", cols))
                custom = definition.get("customKeycodes", [])
                print("  definition: name={!r} matrix={}x{}".format(
                    definition.get("name"), rows, cols))
                print("  customKeycodes[0]:", json.dumps(custom[0], ensure_ascii=False)
                      if custom else None)
                print("  custom names:", [c.get("title") or c.get("shortName")
                                         for c in custom])
            except Exception as e:  # noqa: BLE001
                print("  definition read failed:", repr(e))
            t0 = time.perf_counter()
            live = []
            bad = 0

            def query_keycode(layer, row, col):
                """Per-key query that validates the echoed (layer,row,col);
                drains late replies and retries instead of shifting data."""
                nonlocal bad
                req = struct.pack(">BBBB", CMD_VIA_GET_KEYCODE, layer, row, col)
                for attempt in range(4):
                    d, _, e = xact(proto, req, 300)
                    if d is not None and d[0] == CMD_VIA_GET_KEYCODE and \
                            tuple(d[1:4]) == (layer, row, col):
                        return kc_name(struct.unpack(">H", d[4:6])[0])
                    bad += 1
                    if d is None:
                        print("     keycode query timeout at L{} [{},{}]".format(
                            layer, row, col))
                    try:                      # drop any late/stale reply
                        for _ in range(4):
                            if not proto.dev.read(32, timeout_ms=80):
                                break
                    except Exception:  # noqa: BLE001
                        pass
                return "??"

            for layer in range(layers):
                grid = []
                for row in range(rows):
                    line = []
                    for col in range(cols):
                        line.append(query_keycode(layer, row, col))
                    grid.append(line)
                live.append(grid)
            print("  live keymap read in {:.0f} ms ({} cells, {} bad replies)".format(
                (time.perf_counter() - t0) * 1000, layers * rows * cols, bad))
            for li, grid in enumerate(live):
                print("   L{} bottom row: {}".format(li, " ".join(grid[3])))
            print("  non-basic cells:")
            for li, grid in enumerate(live):
                for ri, line in enumerate(grid):
                    for ci, v in enumerate(line):
                        if not v.startswith(("KC_", "LT2(")) and v not in ("KC_NO",):
                            print("     L{} [{},{}] = {}".format(li, ri, ci, v))

            # buffered read (0x12) for comparison / timing
            try:
                t0 = time.perf_counter()
                total = layers * rows * cols * 2
                buf = b""
                addr = 0
                while addr < total:
                    size = min(28, total - addr)
                    d, _, e = xact(proto, struct.pack(
                        ">BBBB", 0x12, addr >> 8, addr & 0xFF, size), 300)
                    if d is None or d[0] != 0x12:
                        raise RuntimeError("buffer read failed at {}: {}".format(addr, e))
                    buf += bytes(d[4:4 + size])
                    addr += size
                ms = (time.perf_counter() - t0) * 1000
                same = all(kc_name(struct.unpack(">H", buf[2 * (li * rows * cols + ri * cols + ci):
                                                      2 * (li * rows * cols + ri * cols + ci) + 2])[0])
                           == live[li][ri][ci]
                           for li in range(layers) for ri in range(rows) for ci in range(cols))
                print("  buffered keymap read: {:.0f} ms, {} bytes, matches per-key: {}".format(
                    ms, len(buf), same))
            except Exception as e:  # noqa: BLE001
                print("  buffered read failed:", repr(e))
            if uid == backup_uid and args.json:
                compare(args.json, live)

            # matrix poll
            print("  polling matrix for {:.0f}s ...".format(args.seconds))
            prev = None
            times, timeouts, mismatches = [], 0, 0
            t_ok = time.monotonic()
            stalls = []
            end = time.monotonic() + args.seconds
            while time.monotonic() < end:
                d, ms, err = xact(proto, struct.pack("<BB", 0x02, 0x03), 250)
                now = time.monotonic()
                if d is None or d[0] != 0x02 or d[1] != 0x03:
                    if d is None:
                        timeouts += 1
                    else:
                        mismatches += 1
                    print("    [{:.3f}s] matrix {} reply={!r} err={}".format(
                        args.seconds - (end - now),
                        "TIMEOUT" if d is None else "MISMATCH",
                        None if d is None else bytes(d[:6]), err))
                    continue
                times.append(ms)
                if now - t_ok > 0.020:
                    stalls.append((args.seconds - (end - now),
                                   (now - t_ok) * 1000.0))
                t_ok = now
                bpr = (cols + 7) // 8
                rows_now = [int.from_bytes(
                    d[2 + r * bpr:2 + (r + 1) * bpr], "big") for r in range(rows)]
                if prev is None:
                    print("    first reply:", d[:2 + rows * bpr].hex(" "))
                for r, (a, b) in enumerate(zip(rows_now, prev or rows_now)):
                    if a != b:
                        for c in range(cols):
                            if (a ^ b) >> c & 1:
                                print("    [{:.3f}s] {} row={} col={} raw={:#06x}".format(
                                    args.seconds - (end - time.monotonic()),
                                    "PRESS  " if a >> c & 1 else "RELEASE", r, c, a))
                prev = rows_now
                time.sleep(0.01)
            if times:
                print("  polls={} timeouts={} mismatches={} roundtrip ms: "
                      "min={:.2f} avg={:.2f} max={:.2f}".format(
                          len(times), timeouts, mismatches,
                          min(times), sum(times) / len(times), max(times)))
            if stalls:
                print("  stalls >20ms between successful polls (t, ms):")
                for t, s in stalls[:60]:
                    print("     {:7.3f}s  {:6.0f} ms".format(t, s))
                print("  stall count:", len(stalls))
        finally:
            dev.close()


def compare(path, live):
    """Compare live keymap with a Vial backup JSON, layer by layer."""
    with open(path, encoding="utf-8") as f:
        backup = json.load(f)["layout"]
    diffs = 0
    skipped = 0
    for li, layer in enumerate(backup):
        if li >= len(live):
            break
        for ri, row in enumerate(layer):
            for ci, v in enumerate(row):
                if v == -1:            # no physical key: firmware value irrelevant
                    skipped += 1
                    continue
                got = live[li][ri][ci] if ri < len(live[li]) and ci < len(live[li][ri]) else "??"
                # compare numeric keycodes: the file may use another spelling
                if qmk_codes.parse_vial_string(v) != qmk_codes.parse_vial_string(got):
                    diffs += 1
                    print("   DIFF L{} [{},{}]: file={} keyboard={}".format(
                        li, ri, ci, v, got))
    print("  diff cells: {} (skipped {} empty positions)".format(diffs, skipped))


if __name__ == "__main__":
    main()
