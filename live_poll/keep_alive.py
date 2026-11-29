"""Keep the Render Free web service awake during Day 4 and Day 5 workshop sessions."""

from __future__ import annotations

import argparse
import time
import urllib.request
from datetime import datetime


def ping_once(url: str, timeout: int = 15) -> tuple[int, float]:
    t0 = time.perf_counter()
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.status, (time.perf_counter() - t0) * 1000.0


def main() -> None:
    parser = argparse.ArgumentParser(description="Ping Render /health periodically so the free tier stays warm.")
    parser.add_argument("--url", default="https://agentic-ai-vap.onrender.com/health")
    parser.add_argument("--interval", type=int, default=240, help="Seconds between pings (default: 240s = 4 min)")
    args = parser.parse_args()

    print(f"Keep-alive started -> {args.url} every {args.interval}s (Ctrl+C to stop)")
    try:
        while True:
            ts = datetime.now().strftime("%H:%M:%S")
            try:
                status, ms = ping_once(args.url)
                print(f"[{ts}] OK HTTP {status} ({ms:.0f} ms)")
            except Exception as exc:
                print(f"[{ts}] WARN {type(exc).__name__}: {exc}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nKeep-alive stopped.")


if __name__ == "__main__":
    main()
