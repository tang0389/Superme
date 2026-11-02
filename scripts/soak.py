"""P9 long-running check against a running Superme: periodic tool calls plus resource samples.

Run in a terminal (the sandbox cannot reach local ports):
    python3 scripts/backend.py run python scripts/soak.py --hours 8
Results land in .local/soak/<UTC time>/ (samples.csv, summary.json). Ctrl+C writes the summary so far.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from mcp.types import Implementation

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ["time", "health_ms", "calls_ok", "calls_failed", "backend_rss_mb", "backend_cpu", "backend_open_files",
          "window_rss_mb", "webkit_rss_mb", "database_mb", "data_dir_mb", "hub_logs_mb", "desktop_log_mb", "errors"]


def run(*command: str) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def process(pid: int) -> tuple[float, float, int]:
    fields = run("ps", "-o", "rss=,%cpu=", "-p", str(pid)).split()
    open_files = max(0, len(run("lsof", "-n", "-P", "-p", str(pid)).splitlines()) - 1)
    return (int(fields[0]) / 1024, float(fields[1]), open_files) if len(fields) == 2 else (0.0, 0.0, 0)


def window_rss() -> float:
    pids = run("pgrep", "-ix", "superme-desktop|superme").split()
    return sum(process(int(pid))[0] for pid in pids)


def webkit_rss() -> float:
    """All WebKit helper processes on the machine (Safari's too); attribute by opening and closing the window."""
    total = 0
    for line in run("ps", "-A", "-o", "rss=,comm=").splitlines():
        rss, _, command = line.strip().partition(" ")
        if "com.apple.WebKit" in command and rss.isdigit():
            total += int(rss)
    return total / 1024


def size_mb(*paths: Path) -> float:
    return sum(path.stat().st_size for path in paths if path.is_file()) / 2**20


def tree_mb(root: Path) -> float:
    return sum(path.stat().st_size for path in root.rglob("*") if path.is_file() and not path.is_symlink()) / 2**20


async def tick(url: str, token: str, upstream: tuple[str, dict] | None) -> tuple[float, int, list[str]]:
    headers = {"Authorization": f"Bearer {token}"}
    errors: list[str] = []
    started = time.perf_counter()
    async with httpx.AsyncClient(timeout=30) as http:
        health = await http.get(f"{url}/health")
    health_ms = (time.perf_counter() - started) * 1000
    if health.status_code != 200:
        errors.append(f"health {health.status_code}")
    ok = 0
    async with Client(StreamableHttpTransport(f"{url}/mcp", headers=headers),
                      client_info=Implementation(name="superme-soak", version="1")) as client:
        async def call(name: str, arguments: dict):
            nonlocal ok
            try:
                result = await client.call_tool(name, arguments, raise_on_error=False)
                if result.is_error:
                    errors.append(f"{name} error")
                else:
                    ok += 1
                return result.structured_content or {}
            except Exception as exc:  # a soak run records failures instead of stopping
                errors.append(f"{name} {type(exc).__name__}")
                return {}
        await call("memory_recall", {"query": "soak"})
        folders = (await call("library_browse", {})).get("folders") or []
        target = None
        for folder in folders:  # every registered folder is browsed and searched each tick
            entries = (await call("library_browse", {"folder": folder["name"]})).get("entries") or []
            hits = (await call("library_search", {"query": "the", "folder": folder["name"], "limit": 5})).get("hits") or []
            # File-name matches come before line matches, so a common query can return no line hit: fall back to a
            # text file named in the hits or at the folder's top level, so every tick also exercises library_read.
            found = (next(({"path": hit["path"], "start_line": hit["line"]} for hit in hits if hit.get("kind") == "line"), None)
                     or next(({"path": hit["path"]} for hit in hits if hit["path"].lower().endswith((".md", ".txt"))), None)
                     or next(({"path": entry["name"]} for entry in entries if entry.get("kind") == "text"), None))
            if target is None and found:
                target = {"folder": folder["name"], **found}
        if target:
            await call("library_read", target)
        elif folders:
            errors.append("library_read no text file to read")
        if upstream:
            await call(*upstream)
    return health_ms, ok, errors


def summarize(rows: list[dict], hours: float) -> dict:
    latencies = sorted(row["health_ms"] for row in rows)
    rss = [(row["elapsed_h"], row["backend_rss_mb"]) for row in rows]
    late = [(h, value) for h, value in rss if h >= 1.0]
    slope = statistics.linear_regression(*zip(*late)).slope if len(late) >= 2 else None
    failed = sum(row["calls_failed"] for row in rows)
    per_call: dict[str, int] = {}
    for row in rows:
        for error in filter(None, row["errors"].split("; ")):
            per_call[error] = per_call.get(error, 0) + 1
    summary = {
        "samples": len(rows), "planned_hours": hours, "elapsed_hours": round(rows[-1]["elapsed_h"], 3) if rows else 0,
        "calls_ok": sum(row["calls_ok"] for row in rows), "calls_failed": failed, "failures_by_call": per_call,
        "idle_backend_rss_mb": rows[0].get("idle_backend_rss_mb") if rows else None,
        "webkit_rss_mb_end": rows[-1]["webkit_rss_mb"] if rows else None,
        "data_dir_mb_end": rows[-1]["data_dir_mb"] if rows else None,
        "backend_rss_mb": {"start": rss[0][1] if rss else None, "end": rss[-1][1] if rss else None,
                           "max": max((v for _, v in rss), default=None),
                           "slope_mb_per_h_from_hour_2": None if slope is None else round(slope, 3)},
        "open_files": {"start": rows[0]["backend_open_files"] if rows else None, "end": rows[-1]["backend_open_files"] if rows else None},
        "health_ms": {"p50": statistics.median(latencies) if latencies else None,
                      "p95": statistics.quantiles(latencies, n=20)[18] if len(latencies) >= 20 else None,
                      "max": latencies[-1] if latencies else None},
        "window_rss_mb_end": rows[-1]["window_rss_mb"] if rows else None,
        "hub_logs_mb_end": rows[-1]["hub_logs_mb"] if rows else None,
        "desktop_log_mb_per_h": round((rows[-1]["desktop_log_mb"] - rows[0]["desktop_log_mb"]) / max(rows[-1]["elapsed_h"], 1e-9), 3) if len(rows) > 1 else None,
    }
    summary["pass"] = {
        "no_failed_calls": failed == 0,
        "rss_slope_below_5mb_per_h": slope is not None and slope < 5,
        "open_files_growth_at_most_10": bool(rows) and rows[-1]["backend_open_files"] - rows[0]["backend_open_files"] <= 10,
        "health_p95_below_300ms": summary["health_ms"]["p95"] is not None and summary["health_ms"]["p95"] < 300,
        "hub_logs_at_most_4mb": bool(rows) and rows[-1]["hub_logs_mb"] <= 4,
    }
    return summary


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hours", type=float, default=8.0)
    parser.add_argument("--interval", type=float, default=60.0, help="seconds between ticks")
    parser.add_argument("--data-dir", type=Path, default=ROOT / ".local/backend/state/desktop")
    parser.add_argument("--upstream-tool", default=None, help="also call this side-effect-free upstream gateway tool each tick")
    parser.add_argument("--upstream-args", default="{}", help="JSON arguments for --upstream-tool")
    args = parser.parse_args()
    server = json.loads((args.data_dir / "server.json").read_text())
    token = (args.data_dir / "config/token").read_text().strip()
    upstream = (args.upstream_tool, json.loads(args.upstream_args)) if args.upstream_tool else None
    out = ROOT / ".local/soak" / datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    logs = args.data_dir / "logs"
    rows: list[dict] = []
    idle_rss = process(int(server["pid"]))[0]  # before this script sends any load
    begin = time.monotonic()
    print(f"Soaking {server['url']} (pid {server['pid']}) for {args.hours} h; writing {out}")
    with open(out / "samples.csv", "w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS + ["elapsed_h"])
        writer.writeheader()
        try:
            while time.monotonic() - begin < args.hours * 3600:
                started = time.monotonic()
                try:
                    health_ms, ok, errors = await tick(server["url"], token, upstream)
                except Exception as exc:
                    health_ms, ok, errors = 30000.0, 0, [f"tick {type(exc).__name__}"]
                rss, cpu, open_files = process(int(server["pid"]))
                row = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "health_ms": round(health_ms, 1),
                       "calls_ok": ok, "calls_failed": len(errors), "backend_rss_mb": round(rss, 1), "backend_cpu": cpu,
                       "backend_open_files": open_files, "window_rss_mb": round(window_rss(), 1), "webkit_rss_mb": round(webkit_rss(), 1),
                       "data_dir_mb": round(tree_mb(args.data_dir), 2),
                       "database_mb": round(size_mb(args.data_dir / "state/superme.sqlite"), 2),
                       "hub_logs_mb": round(size_mb(*logs.glob("hub.jsonl*")), 3),
                       "desktop_log_mb": round(size_mb(logs / "desktop-backend.log"), 3), "errors": "; ".join(errors),
                       "elapsed_h": round((time.monotonic() - begin) / 3600, 4)}
                writer.writerow(row)
                rows.append(dict(row, idle_backend_rss_mb=round(idle_rss, 1)))
                handle.flush()
                print(f"{row['time']}  health {row['health_ms']} ms  calls {ok} ok / {len(errors)} failed  rss {row['backend_rss_mb']} MB")
                await asyncio.sleep(max(0.0, args.interval - (time.monotonic() - started)))
        except (KeyboardInterrupt, asyncio.CancelledError):
            print("Interrupted; writing the summary so far.")
    summary = summarize(rows, args.hours)
    (out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 0 if all(summary["pass"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
