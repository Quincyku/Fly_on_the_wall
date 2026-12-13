"""Does the fly have internet inside the elevator, with the doors closed?

Run this on the Pi (on its battery), ride up and down a few times, then press Ctrl+C.
Once a second it tries to reach the language model's server and writes one line to a
CSV file. At the end it prints how often it worked and the longest time with no network.

    python tools/net_probe.py                     # default: api.anthropic.com, once a second
    python tools/net_probe.py --label elevator-A  # the label goes in the file name

While it runs, type a note and press Enter to mark a moment (for example: in, closed, open3, out).
The note is saved on the next line, so afterwards you can see what happened during each ride.

Only the Python standard library is used. Nothing is sent: it opens a connection and closes it.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import socket
import ssl
import statistics
import sys
import threading
import time
from pathlib import Path


def probe(host: str, port: int, timeout: float, tls: bool = True) -> tuple[bool, float, str]:
    """One try. Returns (worked, milliseconds, error text)."""
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            if tls:
                with ssl.create_default_context().wrap_socket(sock, server_hostname=host):
                    pass
        return True, (time.monotonic() - t0) * 1000, ""
    except Exception as e:  # noqa: BLE001  no route, timeout, DNS...
        return False, (time.monotonic() - t0) * 1000, type(e).__name__


def wifi_signal() -> str:
    """Wi-Fi signal in dBm on a Raspberry Pi (Linux). Empty on other systems."""
    try:
        for line in Path("/proc/net/wireless").read_text().splitlines()[2:]:
            parts = line.split()
            return parts[3].rstrip(".")
    except (OSError, IndexError):
        pass
    return ""


def summarize(rows: list[dict]) -> dict:
    """Numbers for the end: share that worked, longest gap, typical delay."""
    tries = [r for r in rows if r["ok"] != ""]
    ok = [r for r in tries if r["ok"] == 1]
    longest = current = 0.0
    gap_start = None
    for r in tries:
        if r["ok"] == 0:
            gap_start = r["t"] if gap_start is None else gap_start
            current = r["t"] - gap_start + r["ms"] / 1000
            longest = max(longest, current)
        else:
            gap_start = None
    return {
        "tries": len(tries),
        "worked": len(ok),
        "share": (len(ok) / len(tries)) if tries else 0.0,
        "longest_gap_s": round(longest, 1),
        "median_ms": round(statistics.median(r["ms"] for r in ok)) if ok else None,
        "slowest_ms": round(max(r["ms"] for r in ok)) if ok else None,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Check the network from inside the elevator")
    p.add_argument("--host", default="api.anthropic.com")
    p.add_argument("--port", type=int, default=443)
    p.add_argument("--every", type=float, default=1.0, help="seconds between tries")
    p.add_argument("--timeout", type=float, default=2.0)
    p.add_argument("--label", default="ride")
    p.add_argument("--seconds", type=float, default=0, help="stop by itself after this long (0 = until Ctrl+C)")
    p.add_argument("--no-tls", action="store_true", help="only open the connection (for testing this script)")
    a = p.parse_args(argv)

    out = Path(f"net_{a.label}_{dt.datetime.now():%Y%m%d_%H%M%S}.csv")
    rows: list[dict] = []
    notes: list[str] = []

    def read_notes() -> None:
        for line in sys.stdin:
            notes.append(line.strip())

    if sys.stdin and sys.stdin.isatty():
        threading.Thread(target=read_notes, daemon=True).start()

    print(f"probing {a.host}:{a.port} every {a.every:g} s. Writing {out}. Ctrl+C to stop.")
    start = time.monotonic()
    try:
        with out.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["clock", "seconds", "ok", "ms", "error", "wifi_dbm", "note"])
            while True:
                t = time.monotonic() - start
                if a.seconds and t >= a.seconds:
                    break
                ok, ms, err = probe(a.host, a.port, a.timeout, tls=not a.no_tls)
                note = " | ".join(notes)
                notes.clear()
                sig = wifi_signal()
                rows.append({"t": t, "ok": int(ok), "ms": ms})
                w.writerow([f"{dt.datetime.now():%H:%M:%S}", f"{t:.1f}", int(ok), f"{ms:.0f}", err, sig, note])
                f.flush()
                print(f"{t:6.1f}s  {'ok  ' if ok else 'FAIL'} {ms:5.0f} ms  {err:16} {sig and sig + ' dBm' or ''}  {note}")
                time.sleep(max(0.0, a.every - (time.monotonic() - start - t)))
    except KeyboardInterrupt:
        pass
    s = summarize(rows)
    print(f"\n{s['worked']} of {s['tries']} tries worked ({s['share']:.0%}). "
          f"Longest time with no network: {s['longest_gap_s']} s. "
          f"Typical delay: {s['median_ms']} ms, slowest: {s['slowest_ms']} ms.")
    print(f"Saved to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
