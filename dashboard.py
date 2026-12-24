"""Unified laptop app: tracker + dashboard + finder, served on 127.0.0.1:8765.

Phone-first PWA. Optional PIN and Cloudflare tunnel for the phone link.
Closing the browser tab does not stop the finder or this server.
Never includes webhooks, tokens, PINs, or other secrets in responses.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import changelog

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LOGS = ROOT / "logs"
WEB = ROOT / "web"
# 2026.12.15-1: the Pi sets VINTED_APP_HOST=0.0.0.0 so the tracker is reachable on the home network
# (still behind the PIN: only 127.0.0.1 counts as local). The laptop default stays 127.0.0.1.
HOST = (os.environ.get("TRACKER_APP_HOST") or os.environ.get("VINTED_APP_HOST") or "127.0.0.1").strip() or "127.0.0.1"
try:
    PORT = int(os.environ.get("TRACKER_APP_PORT") or 8765)
except ValueError:
    PORT = 8765
LONDON = ZoneInfo("Europe/London")
REFRESH_SEC = 15

WATCH_PID = DATA / "watch.pid"
BOT_PID = DATA / "discord_bot.pid"
SUP_PID = DATA / "supervise.pid"
DASH_PID = DATA / "dashboard.pid"
HB = DATA / "watch.heartbeat"
PAUSED = DATA / "paused.flag"
DISABLED = DATA / "supervise.disabled"
BOT_POSTS = DATA / "bot_posts.json"
PURCHASES = DATA / "purchases.jsonl"
QUICK_STATE = DATA / "quick_state.json"
SEARCHES = ROOT / "searches.yaml"

SECRET_KEYS = re.compile(r"(webhook|token|secret|password|authorization)", re.I)
WEBHOOK_RE = re.compile(r"https?://(?:discord(?:app)?\.com/api/webhooks|discord\.com/api/webhooks)/\S+", re.I)
TOKENISH_RE = re.compile(r"\b[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{20,}\b")


def _now() -> datetime:
    return datetime.now(LONDON)


def _fmt(ts: datetime | None) -> str:
    if ts is None:
        return "—"
    return ts.astimezone(LONDON).strftime("%a %d %b %H:%M:%S")


def _process_alive(pid: int) -> bool:
    """True if pid is a live process. os.kill(pid, 0) raises WinError 87 on Windows
    even when the process is running, so we must not use it as a liveness check there."""
    if pid is None or int(pid) <= 0:
        return False
    pid = int(pid)
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if h:
                k.CloseHandle(h)
                return True
            return False
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _pid_from_file(pid_path: Path) -> int | None:
    if not pid_path.exists():
        return None
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip().split()[0])
    except (ValueError, OSError):
        return None
    return pid if pid > 0 else None


_PROC_CACHE: tuple[float, list[dict]] = (0.0, [])


def _iter_finder_procs(force: bool = False) -> list[dict]:
    """Running VintedFinder python processes: {pid, ppid, cmd}. Cached briefly."""
    global _PROC_CACHE
    now = time.time()
    if not force and _PROC_CACHE[1] and now - _PROC_CACHE[0] < 3:
        return _PROC_CACHE[1]
    rows: list[dict] = []
    if sys.platform == "win32":
        try:
            r = subprocess.run(
                [
                    "powershell.exe", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and "
                    "($_.CommandLine -like '*VintedFinder*' -or $_.CommandLine -like '*vinted-scanner*') "
                    "-and $_.Name -match 'python' } | "
                    "Select-Object ProcessId,ParentProcessId,CommandLine | ConvertTo-Json -Compress",
                ],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            data = json.loads(r.stdout or "[]")
            if isinstance(data, dict):
                data = [data]
            for rec in data or []:
                try:
                    rows.append({
                        "pid": int(rec.get("ProcessId")),
                        "ppid": int(rec.get("ParentProcessId") or 0),
                        "cmd": str(rec.get("CommandLine") or ""),
                    })
                except (TypeError, ValueError):
                    continue
        except Exception:
            rows = []
    else:
        import pathlib as _pl
        for cmdf in _pl.Path("/proc").glob("*/cmdline"):
            try:
                pid = int(cmdf.parent.name)
                cmd = cmdf.read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
                ppid = 0
                try:
                    for ln in _pl.Path(f"/proc/{pid}/status").read_text().splitlines():
                        if ln.startswith("PPid:"):
                            ppid = int(ln.split()[1]); break
                except (OSError, ValueError):
                    pass
                if "vinted" in cmd.lower():
                    rows.append({"pid": pid, "ppid": ppid, "cmd": cmd})
            except (OSError, ValueError):
                continue
    _PROC_CACHE = (now, rows)
    return rows


def _pids_for(needle: str) -> list[int]:
    needle_l = needle.lower()
    hits = [r for r in _iter_finder_procs() if needle_l in r["cmd"].lower()]
    return [r["pid"] for r in hits]


def _worker_pid(needle: str, pid_path: Path | None = None) -> int | None:
    """Prefer the venv-launcher's child worker; fall back to any match or a live pid file."""
    needle_l = needle.lower()
    hits = [r for r in _iter_finder_procs() if needle_l in r["cmd"].lower()]
    if hits:
        pids = {r["pid"] for r in hits}
        workers = [r for r in hits if r["ppid"] in pids]
        chosen = workers[0] if workers else hits[0]
        return chosen["pid"]
    if pid_path is not None:
        pid = _pid_from_file(pid_path)
        if pid and _process_alive(pid):
            return pid
    return None


def _pid_alive(pid_path: Path, needle: str) -> int | None:
    """Live pid for this finder process. Handles Windows and venv launcher + worker pairs."""
    return _worker_pid(needle, pid_path)


def _heartbeat_fresh(max_age: float = 600) -> bool:
    ts, _note = _parse_heartbeat()
    if ts is None:
        return False
    try:
        return (_now() - ts).total_seconds() <= max_age
    except Exception:
        return False


def _interval_sec() -> int:
    # Mirror watch.py + searches.yaml, do not change the running finder.
    # With FASTLANE_ON and in_window() always True, main interval is max(150, 210) = 210s.
    try:
        import yaml
        raw = yaml.safe_load(SEARCHES.read_text(encoding="utf-8")) or {}
        minutes = float((raw.get("watcher") or {}).get("interval_minutes") or 2.5)
        base = int(minutes * 60)
    except Exception:
        base = 150
    # Fast lane is on in watch.py (FASTLANE_ON = True), so main checks use 210s.
    return max(base, 210)


def _parse_last_run() -> datetime | None:
    try:
        st = json.loads(QUICK_STATE.read_text(encoding="utf-8"))
        last = str(st.get("last_run") or "")
        if not last:
            return None
        dt = datetime.fromisoformat(last)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=LONDON)
        return dt.astimezone(LONDON)
    except Exception:
        return None


def _parse_heartbeat() -> tuple[datetime | None, str]:
    if not HB.exists():
        return None, ""
    try:
        parts = HB.read_text(encoding="utf-8").strip().split(None, 2)
        ts = datetime.fromtimestamp(int(float(parts[0])), tz=LONDON)
        note = parts[2] if len(parts) > 2 else (parts[1] if len(parts) > 1 else "")
        # note may start with pid
        if note.isdigit() and len(parts) > 2:
            pass
        return ts, parts[-1] if parts else ""
    except Exception:
        return None, ""


def _status() -> str:
    paused = PAUSED.exists()
    watch = _pid_alive(WATCH_PID, "watch.py")
    # Fresh heartbeat is enough: pid files / os.kill can miss the live worker on Windows.
    alive = bool(watch) or _heartbeat_fresh()
    if paused and (watch or _heartbeat_fresh()):
        return "paused"
    if alive and not DISABLED.exists():
        return "running"
    if alive and DISABLED.exists() and paused:
        return "paused"
    if DISABLED.exists() and not watch:
        return "off"
    if alive:
        return "running"
    return "off"


def _process_table() -> list[dict]:
    names = {
        "watch.py": WATCH_PID,
        "discord_bot.py": BOT_PID,
        "supervise_win.py": SUP_PID,
    }
    rows = []
    for needle, path in names.items():
        pid = _pid_alive(path, needle)
        rows.append({"name": needle, "pid": pid, "running": bool(pid)})
    return rows


def _cpu_ram() -> dict:
    """CPU % and RAM for finder processes (watch, bot, supervisor, and their workers)."""
    pids = []
    for needle in ("watch.py", "discord_bot.py", "supervise_win.py"):
        pids.extend(_pids_for(needle))
    # Unique, live pids only
    pids = [p for p in dict.fromkeys(pids) if _process_alive(p)]
    if not pids or sys.platform != "win32":
        return {"cpu_pct": None, "ram_mb": None, "pids": pids}
    try:
        ram_mb, cpu_pct = _win_cpu_ram(pids)
        return {"cpu_pct": cpu_pct, "ram_mb": ram_mb, "pids": pids}
    except Exception:
        return {"cpu_pct": None, "ram_mb": None, "pids": pids}


def _win_cpu_ram(pids: list[int]) -> tuple[float, float]:
    import ctypes
    from ctypes import wintypes

    psapi = ctypes.WinDLL("psapi")
    k = ctypes.WinDLL("kernel32")

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    def ft_to_100ns(ft: FILETIME) -> int:
        return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    access = PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_QUERY_INFORMATION | PROCESS_VM_READ

    def sample() -> tuple[int, int]:
        ram = 0
        cpu = 0
        for pid in pids:
            h = k.OpenProcess(access, False, pid)
            if not h:
                continue
            mem = PROCESS_MEMORY_COUNTERS()
            mem.cb = ctypes.sizeof(mem)
            if psapi.GetProcessMemoryInfo(h, ctypes.byref(mem), ctypes.sizeof(mem)):
                ram += int(mem.WorkingSetSize)
            ctime, etime, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
            if k.GetProcessTimes(h, ctypes.byref(ctime), ctypes.byref(etime), ctypes.byref(kernel), ctypes.byref(user)):
                cpu += ft_to_100ns(kernel) + ft_to_100ns(user)
            k.CloseHandle(h)
        return ram, cpu

    ram1, cpu1 = sample()
    t1 = time.perf_counter()
    time.sleep(0.25)
    ram2, cpu2 = sample()
    t2 = time.perf_counter()
    # FILETIME is 100ns units; process times are sum of all threads (can exceed 100% on multi-core).
    ncores = os.cpu_count() or 1
    elapsed = max(t2 - t1, 0.001)
    cpu_pct = ((cpu2 - cpu1) / 10_000_000) / elapsed / ncores * 100.0
    cpu_pct = max(0.0, min(100.0 * ncores, cpu_pct))
    # Report as percent of the machine (0-100), not of a single core.
    ram_mb = (ram2 or ram1) / (1024 * 1024)
    # Convert to machine share already divided by ncores.
    return round(ram_mb, 1), round(min(cpu_pct, 100.0), 1)


def _safe_item(obj: dict) -> dict:
    out = {}
    for k, v in obj.items():
        if SECRET_KEYS.search(str(k)):
            continue
        if isinstance(v, str) and WEBHOOK_RE.search(v):
            continue
        out[k] = v
    return out


def _recent_finds(limit: int = 20) -> list[dict]:
    if not BOT_POSTS.exists():
        return []
    try:
        data = json.loads(BOT_POSTS.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = []
    if isinstance(data, dict):
        pairs = list(data.items())
    elif isinstance(data, list):
        pairs = [("", rec) for rec in data]
    else:
        return []
    for key, rec in pairs:
        if not isinstance(rec, dict):
            continue
        ts = rec.get("posted_ts")
        try:
            ts_f = float(ts) if ts is not None else 0.0
        except (TypeError, ValueError):
            ts_f = 0.0
        url = rec.get("url") or ""
        if isinstance(url, str) and WEBHOOK_RE.search(url):
            url = ""
        lid = str(rec.get("id") or rec.get("listing_id") or key or "")
        if not lid and url:
            import re as _re
            m = _re.search(r"/items/(\d+)", str(url))
            lid = m.group(1) if m else ""
        rows.append({
            "title": rec.get("title") or rec.get("model") or "Untitled",
            "model": rec.get("model") or "",
            "price": rec.get("price"),
            "all_in": rec.get("all_in"),
            "profit": rec.get("profit"),
            "resale": rec.get("resale") or rec.get("est_resale"),
            "roi": rec.get("roi"),
            "verdict": rec.get("verdict") or rec.get("route") or "",
            "url": url if isinstance(url, str) else "",
            "id": lid,
            "sku": "",
            "photo": rec.get("photo") or rec.get("photo_url") or "",
            "size": rec.get("size") or "",
            "colour": rec.get("colour") or rec.get("color") or "",
            "condition": rec.get("condition") or "",
            "fast_seller": bool(rec.get("fast_seller")),
            "check_model": bool(rec.get("check_model")),
            "misnamed": bool(rec.get("misnamed") or rec.get("misnamed_note")),
            "bundle": bool(rec.get("bundle")),
            "posted_ts": ts_f,
            "posted": _fmt(datetime.fromtimestamp(ts_f, tz=LONDON)) if ts_f else "—",
        })
    rows.sort(key=lambda r: r["posted_ts"], reverse=True)
    rows = rows[:limit]
    try:
        import tracker
        skus = tracker.listing_skus([r["id"] for r in rows if r.get("id")])
        for r in rows:
            r["sku"] = skus.get(str(r.get("id") or ""), "")
    except Exception:
        pass
    try:
        import find_cards
        rows = [find_cards.enrich(r) for r in rows]
    except Exception:
        pass
    return rows


def _week_buys() -> list[dict]:
    if not PURCHASES.exists():
        return []
    cutoff = _now() - timedelta(days=7)
    out = []
    try:
        lines = PURCHASES.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if str(rec.get("event") or "").lower() != "bought":
            continue
        try:
            dt = datetime.fromisoformat(str(rec.get("ts") or ""))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=LONDON)
            dt = dt.astimezone(LONDON)
        except Exception:
            continue
        if dt < cutoff:
            continue
        url = rec.get("url") or ""
        if isinstance(url, str) and WEBHOOK_RE.search(url):
            url = ""
        out.append({
            "title": rec.get("title") or rec.get("model") or "Untitled",
            "model": rec.get("model") or "",
            "paid_all_in": rec.get("paid_all_in"),
            "price": rec.get("price"),
            "profit": rec.get("expected_profit"),
            "size": rec.get("size") or "",
            "photo": rec.get("photo") or "",
            "url": url if isinstance(url, str) else "",
            "ts": _fmt(dt),
            "sku": rec.get("sku") or "",
            "listing_id": rec.get("item_id") or "",
        })
    out.sort(key=lambda r: r["ts"], reverse=True)
    try:
        import tracker
        skus = tracker.listing_skus([r.get("listing_id") or "" for r in out])
        for r in out:
            if not r.get("sku"):
                r["sku"] = skus.get(str(r.get("listing_id") or ""), "")
    except Exception:
        pass
    try:
        import find_cards
        for r in out:
            enriched = find_cards.enrich({**r, "id": r.get("listing_id")})
            if enriched.get("photo") and not r.get("photo"):
                r["photo"] = enriched["photo"]
    except Exception:
        pass
    return out


def status_payload() -> dict:
    last = _parse_last_run()
    hb_ts, hb_note = _parse_heartbeat()
    interval = _interval_sec()
    nxt = None
    if last:
        nxt = last + timedelta(seconds=interval)
    usage = _cpu_ram()
    return {
        "status": _status(),
        "last_check": _fmt(last),
        "next_check": _fmt(nxt),
        "heartbeat": _fmt(hb_ts),
        "heartbeat_note": hb_note if hb_note in {"loop", "cycle", "sleep", "fastlane", "paused"} or len(str(hb_note)) < 24 else "",
        "interval_sec": interval,
        "processes": _process_table(),
        "cpu_pct": usage["cpu_pct"],
        "ram_mb": usage["ram_mb"],
        "recent_finds": _recent_finds(),
        "week_buys": _week_buys(),
        "now": _fmt(_now()),
        "refresh_sec": REFRESH_SEC,
        "time_zone": "Europe/London",
        "version": changelog.latest_version(),
        "laptop_mode": _laptop_mode_status(),
    }


def _run_ps(script: str) -> tuple[bool, str]:
    path = ROOT / script
    if not path.exists():
        return False, f"missing {script}"
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
    try:
        r = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(path),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=90,
            creationflags=creation,
        )
        out = (r.stdout or "") + (r.stderr or "")
        out = WEBHOOK_RE.sub("[webhook]", out)
        out = TOKENISH_RE.sub("[token]", out)
        # Keep it short and secret-free
        lines = [ln for ln in out.splitlines() if ln.strip() and "http" not in ln.lower()]
        return r.returncode == 0, "\n".join(lines[-12:]) or ("ok" if r.returncode == 0 else "failed")
    except Exception as exc:
        return False, type(exc).__name__


def do_checkout(url: str = "", listing_id: str = "") -> dict:
    """Start the headed checkout helper. Never clicks Pay. Local dashboard only."""
    import laptop_checkout
    target = url or listing_id
    if not target:
        return {"ok": False, "status": "error", "message": "No listing URL."}
    result = laptop_checkout.run_job(target)
    status = str((result or {}).get("status") or "error")
    msg = str((result or {}).get("message") or laptop_checkout.user_message(status))
    return {"ok": status in {"checkout", "need_login", "sold", "reserved", "duplicate", "busy", "rate"},
            "status": status, "message": msg}


def _clean_action_detail(msg: str) -> str:
    text = " ".join(str(msg or "").split())
    if not text or text.lower() in {"ok", "failed"}:
        return ""
    if "http" in text.lower() or SECRET_KEYS.search(text):
        return ""
    return text[:180]



def _start_toast(msg: str, st: str) -> str:
    """User-facing Start toast. Prefer the start script's exact line."""
    for line in reversed([ln.strip() for ln in str(msg or "").splitlines() if ln.strip()]):
        if line == "Already running":
            return "Already running"
        low = line.lower()
        if "finder running" in low or line == "Finder is running.":
            return _clean_action_detail(line) or line[:180]
    if st == "running":
        return "Finder is running."
    if st == "paused":
        return "Finder started but is paused."
    return "Finder start requested. Waiting for it to come up."


def do_action(name: str) -> dict:
    if name == "start":
        try:
            if DISABLED.exists():
                DISABLED.unlink()
        except OSError:
            pass
        ok, msg = _run_ps("start_finder.ps1")
        st = _status()
        detail = _clean_action_detail(msg)
        if ok:
            return {"ok": True, "status": st, "message": _start_toast(msg, st)}
        return {"ok": False, "status": st,
                "message": detail or "Could not start the finder. If the laptop was asleep, wait for it to wake and try again."}
    if name == "stop":
        ok, msg = _run_ps("stop_finder.ps1")
        st = _status()
        detail = _clean_action_detail(msg)
        if ok:
            message = "Finder is stopped." if st == "off" else "Finder stop requested. Waiting for it to go off."
            return {"ok": True, "status": st, "message": message}
        return {"ok": False, "status": st, "message": detail or "Could not stop the finder."}
    if name == "pause":
        sys.path.insert(0, str(ROOT))
        import control
        changed = control.set_paused()
        return {"ok": True, "status": _status(), "message": "Finder is paused." if changed else "Finder was already paused."}
    if name == "resume":
        sys.path.insert(0, str(ROOT))
        import control
        changed = control.clear_paused()
        return {"ok": True, "status": _status(), "message": "Finder is running." if changed else "Finder was not paused."}
    if name == "restart":
        _run_ps("stop_finder.ps1")
        time.sleep(1.5)
        try:
            if DISABLED.exists():
                DISABLED.unlink()
        except OSError:
            pass
        ok, msg = _run_ps("start_finder.ps1")
        st = _status()
        detail = _clean_action_detail(msg)
        if ok:
            message = "Finder is running." if st == "running" else "Finder restart requested. Waiting for it to come up."
            return {"ok": True, "status": st, "message": message}
        return {"ok": False, "status": st, "message": detail or "Could not restart the finder."}
    return {"ok": False, "message": "unknown action"}


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vinted Finder</title>
<style>
  :root { --bg:#111418; --card:#1b2026; --ink:#e8eaed; --muted:#9aa3ad; --line:#2a3139;
          --on:#3dd68c; --off:#e25c5c; --paused:#e6b84f; --btn:#2a3139; --accent:#6ea8ff; }
  * { box-sizing: border-box; }
  body { margin:0; font: 15px/1.45 system-ui, Segoe UI, sans-serif; background:var(--bg); color:var(--ink); }
  header { padding:20px 24px 8px; display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; }
  h1 { font-size:20px; font-weight:650; margin:0; }
  .stamp { color:var(--muted); font-size:13px; }
  .wrap { padding:8px 24px 32px; display:grid; gap:16px; max-width:1100px; }
  .row { display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:10px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; }
  .k { color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }
  .v { font-size:18px; margin-top:4px; }
  .status.on { color:var(--on); }
  .status.off { color:var(--off); }
  .status.paused { color:var(--paused); }
  .actions { display:flex; gap:8px; flex-wrap:wrap; }
  button { background:var(--btn); color:var(--ink); border:1px solid var(--line); border-radius:8px;
           padding:8px 14px; font:inherit; cursor:pointer; }
  button:hover { border-color:var(--accent); }
  button:disabled { opacity:.5; cursor:default; }
  table { width:100%; border-collapse:collapse; font-size:14px; }
  th, td { text-align:left; padding:7px 6px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; }
  a { color:var(--accent); text-decoration:none; }
  a:hover { text-decoration:underline; }
  .msg { min-height:1.2em; color:var(--muted); font-size:13px; }
  .hint { color:var(--muted); font-size:13px; margin:0; }
</style>
</head>
<body>
<header>
  <h1>Vinted Finder</h1>
  <div class="stamp" id="stamp">Europe/London</div>
</header>
<div class="wrap">
  <div class="card">
    <div class="row">
      <div><div class="k">Status</div><div class="v status" id="status">…</div></div>
      <div><div class="k">Last check</div><div class="v" id="last_check">…</div></div>
      <div><div class="k">Next main check</div><div class="v" id="next_check">…</div></div>
      <div><div class="k">CPU / RAM</div><div class="v" id="usage">…</div></div>
    </div>
    <p class="hint" id="hb" style="margin-top:10px"></p>
    <div class="actions" style="margin-top:14px">
      <button data-act="start">Start</button>
      <button data-act="stop">Stop</button>
      <button data-act="pause" id="btn-pause">Pause</button>
      <button data-act="restart">Update / Restart</button>
    </div>
    <p class="msg" id="msg"></p>
    <p class="hint">Closing this tab does not stop the finder. Pause skips checks until you resume. Update / Restart reloads after replacing files. Checkout on laptop opens Vinted checkout and never clicks Pay — you pay in the window.</p>
  </div>
  <div class="card">
    <div class="k" style="margin-bottom:8px">This week's buys</div>
    <div id="buys">Loading…</div>
  </div>
  <div class="card">
    <div class="k" style="margin-bottom:8px">Recent finds</div>
    <div id="finds">Loading…</div>
  </div>
</div>
<script>
const £ = (n) => (n === null || n === undefined || n === "") ? "—" : "£" + Number(n).toFixed(2);
function money(n){ return £(n); }
function link(url, text){
  if (!url) return text || "";
  const a = document.createElement("a");
  a.href = url; a.target = "_blank"; a.rel = "noopener"; a.textContent = text || "Open";
  return a.outerHTML;
}
function checkoutCell(x){
  const id = (x && (x.id || "")) + "";
  const url = (x && (x.url || "")) + "";
  if (!id && !url) return "—";
  const b = document.createElement("button");
  b.type = "button"; b.className = "co"; b.textContent = "Checkout on laptop";
  b.dataset.coId = id; b.dataset.coUrl = url;
  return b.outerHTML;
}
async function checkout(id, url, btn){
  const msg = document.getElementById("msg");
  msg.textContent = "Opening checkout on this laptop…";
  if (btn) btn.disabled = true;
  try {
    const r = await fetch("/api/checkout", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({id: id || "", url: url || ""})
    });
    const d = await r.json();
    msg.textContent = d.message || (d.ok ? "Done." : "Could not open checkout.");
  } catch (e) {
    msg.textContent = "Could not reach the checkout helper.";
  } finally {
    if (btn) btn.disabled = false;
  }
}
function table(headers, rows){
  if (!rows.length) return "<p class='hint'>Nothing to show yet.</p>";
  const th = headers.map(h => `<th>${h}</th>`).join("");
  const body = rows.map(r => "<tr>" + r.map(c => `<td>${c}</td>`).join("") + "</tr>").join("");
  return `<table><thead><tr>${th}</tr></thead><tbody>${body}</tbody></table>`;
}
async function refresh(){
  try {
    const r = await fetch("/api/status");
    const d = await r.json();
    const st = d.status || "off";
    const el = document.getElementById("status");
    el.textContent = st.charAt(0).toUpperCase() + st.slice(1);
    el.className = "v status " + st;
    document.getElementById("last_check").textContent = d.last_check;
    document.getElementById("next_check").textContent = d.next_check;
    const cpu = (d.cpu_pct === null || d.cpu_pct === undefined) ? "—" : d.cpu_pct.toFixed(1) + "%";
    const ram = (d.ram_mb === null || d.ram_mb === undefined) ? "—" : d.ram_mb.toFixed(1) + " MB";
    document.getElementById("usage").textContent = cpu + "  ·  " + ram;
    document.getElementById("stamp").textContent = d.now + "  ·  " + d.time_zone;
    const procs = (d.processes || []).map(p => p.name.replace(".py","") + (p.running ? " on" : " off")).join(" · ");
    document.getElementById("hb").textContent = "Main interval " + d.interval_sec + "s  ·  " + procs + (d.heartbeat ? "  ·  last activity " + d.heartbeat : "");
    document.getElementById("btn-pause").textContent = st === "paused" ? "Resume" : "Pause";
    document.getElementById("btn-pause").dataset.act = st === "paused" ? "resume" : "pause";
    document.getElementById("finds").innerHTML = table(
      ["When","Title","Price","All-in","Profit","Verdict","Checkout"],
      (d.recent_finds||[]).map(x => [x.posted, link(x.url, x.title), money(x.price), money(x.all_in), money(x.profit), x.verdict || "—", checkoutCell(x)])
    );
    document.getElementById("buys").innerHTML = table(
      ["When","Title","Paid","Profit","Size"],
      (d.week_buys||[]).map(x => [x.ts, link(x.url, x.title), money(x.paid_all_in), money(x.profit), x.size || "—"])
    );
  } catch (e) {
    document.getElementById("msg").textContent = "Could not reach the dashboard server.";
  }
}
async function act(name){
  const msg = document.getElementById("msg");
  const labels = {start:"Starting…", stop:"Stopping…", restart:"Restarting…", pause:"Pausing…", resume:"Resuming…"};
  const want = {start:"running", stop:"off", restart:"running", pause:"paused", resume:"running"};
  const done = {start:"Finder is running.", stop:"Finder is stopped.", restart:"Finder is running.", pause:"Finder is paused.", resume:"Finder is running."};
  const timeout = {start:"Start was sent, but the finder has not come up yet. Check again in a moment.", stop:"Stop was sent, but the finder still looks like it is running.", restart:"Restart was sent, but the finder has not come up yet. Check again in a moment.", pause:"Pause was sent, but the status has not changed yet.", resume:"Resume was sent, but the finder has not come up yet. Check again in a moment."};
  const btn = document.querySelector('button[data-act="'+name+'"]');
  const prev = btn ? btn.textContent : "";
  msg.textContent = labels[name] || "Working…";
  document.querySelectorAll("button[data-act]").forEach(b => b.disabled = true);
  if (btn) btn.textContent = labels[name] || "Working…";
  try {
    const r = await fetch("/api/" + name, {method:"POST"});
    const d = await r.json();
    if (!d.ok) {
      msg.textContent = d.message || "Failed.";
      await refresh();
      return;
    }
    const target = want[name];
    if (target) {
      const t0 = Date.now();
      let st = d.status || "";
      while (Date.now() - t0 < 25000) {
        const s = await fetch("/api/status");
        const payload = await s.json();
        st = payload.status || st;
        const el = document.getElementById("status");
        if (el && st) {
          el.textContent = st.charAt(0).toUpperCase() + st.slice(1);
          el.className = "v status " + st;
        }
        if (st === target) break;
        await new Promise(res => setTimeout(res, 700));
      }
      msg.textContent = (st === target) ? (d.message || done[name]) : (timeout[name] || "Timed out waiting for the finder.");
    } else {
      msg.textContent = d.message || (d.ok ? "Done." : "Failed.");
    }
    await refresh();
  } catch (e) {
    msg.textContent = "Could not reach the app on the laptop. If this machine was asleep, wait for it to wake and try again.";
  } finally {
    if (btn && prev) btn.textContent = prev;
    document.querySelectorAll("button[data-act]").forEach(b => b.disabled = false);
  }
}
document.querySelectorAll("button[data-act]").forEach(b => b.addEventListener("click", ev => {
  ev.preventDefault();
  act(ev.currentTarget.dataset.act);
}));
document.getElementById("finds").addEventListener("click", ev => {
  const b = ev.target.closest("button.co");
  if (!b) return;
  ev.preventDefault();
  checkout(b.dataset.coId || "", b.dataset.coUrl || "", b);
});
refresh();
setInterval(refresh, 15000);
</script>
</body>
</html>
"""


MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}

_LOGIN_HITS: list[float] = []


def _login_ok() -> bool:
    now = time.time()
    _LOGIN_HITS[:] = [t for t in _LOGIN_HITS if now - t < 60]
    if len(_LOGIN_HITS) >= 8:
        return False
    _LOGIN_HITS.append(now)
    return True


def _web_file(rel: str) -> Path | None:
    rel = (rel or "").lstrip("/")
    if not rel or rel.endswith("/"):
        rel = (rel or "") + "index.html"
    if ".." in Path(rel).parts:
        return None
    path = (WEB / rel).resolve()
    try:
        path.relative_to(WEB.resolve())
    except ValueError:
        return None
    return path if path.is_file() else None


def handle_auth(path: str, body: dict, cookie: str, is_local: bool, secure: bool) -> tuple[int, dict, str | None]:
    import app_auth
    if path == "/api/auth/status":
        pin_set = app_auth.pin_is_set()
        ok = app_auth.session_ok(app_auth.parse_cookie(cookie)) or (is_local and not pin_set)
        return 200, {"ok": ok, "pin_set": pin_set, "is_local": is_local}, None
    if path == "/api/auth/setup":
        if not is_local:
            return 403, {"ok": False, "message": "Set the PIN on the laptop first."}, None
        if app_auth.pin_is_set():
            return 400, {"ok": False, "message": "A PIN is already set. Use Change PIN."}, None
        try:
            app_auth.set_pin(str(body.get("pin") or ""))
        except ValueError as exc:
            return 400, {"ok": False, "message": str(exc)}, None
        tok = app_auth.issue_session()
        return 200, {"ok": True, "message": "PIN saved."}, app_auth.cookie_header(tok, secure)
    if path == "/api/auth/login":
        if not _login_ok():
            return 429, {"ok": False, "message": "Too many attempts. Wait a minute."}, None
        if not app_auth.verify_pin(str(body.get("pin") or "")):
            return 401, {"ok": False, "message": "That PIN is not correct."}, None
        tok = app_auth.issue_session()
        return 200, {"ok": True, "message": "Signed in."}, app_auth.cookie_header(tok, secure)
    if path == "/api/auth/change":
        if not app_auth.authorized(cookie, True):
            return 401, {"ok": False, "message": "Sign in first."}, None
        try:
            app_auth.change_pin(str(body.get("pin") or ""), str(body.get("new_pin") or ""))
        except ValueError as exc:
            return 400, {"ok": False, "message": str(exc)}, None
        return 200, {"ok": True, "message": "PIN changed."}, None
    if path == "/api/auth/logout":
        return 200, {"ok": True, "message": "Signed out."}, app_auth.clear_cookie_header(secure)
    return 404, {"ok": False, "message": "not found"}, None


def handle_tracker(method: str, path: str, body: dict) -> tuple[int, dict]:
    import tracker
    if path == "/api/tracker/items" and method == "GET":
        rows = tracker.items(include_voided=True)
        try:
            import find_cards
            for r in rows:
                if not r.get("photo") and r.get("listing_id"):
                    ph = find_cards.photo_for(str(r.get("listing_id")))
                    if ph:
                        r["photo"] = ph
        except Exception:
            pass
        return 200, {"ok": True, "items": rows}
    if path == "/api/tracker/items" and method == "POST":
        item = tracker.upsert(body or {})
        return 200, {"ok": True, "sku": item["sku"], "item": item}
    if path == "/api/tracker/stats":
        return 200, {"ok": True, **tracker.stats()}
    if path == "/api/tracker/from-find" and method == "POST":
        sku = tracker.add_from_purchase({
            "item_id": body.get("listing_id") or body.get("id"),
            "url": body.get("url"),
            "title": body.get("title"),
            "model": body.get("model"),
            "paid_all_in": body.get("paid_all_in") or body.get("price"),
            "expected_profit": body.get("expected_profit"),
            "photo": body.get("photo"),
            "size": body.get("size"),
            "colour": body.get("colour"),
            "condition": body.get("condition"),
        }, who="dashboard")
        return 200, {"ok": True, "sku": sku, "item": tracker.get(sku)}
    if path == "/api/tracker/todo" and method == "GET":
        out = tracker.todos()
        try:  # same photo fallback as /items: the finder card's photo when the tracker row has none
            import find_cards

            def _fill(rows):
                for r in rows or []:
                    if isinstance(r, dict) and not r.get("photo") and r.get("listing_id"):
                        ph = find_cards.photo_for(str(r.get("listing_id")))
                        if ph:
                            r["photo"] = ph
            for blk in out.values():
                if isinstance(blk, dict):
                    _fill(blk.get("items"))
                    for g in blk.get("by_location") or []:
                        _fill(g.get("items"))
        except Exception:
            pass
        return 200, {"ok": True, **out}
    if path == "/api/tracker/event" and method == "POST":
        try:
            item = tracker.apply_event(body or {}, who=str((body or {}).get("who") or "email"))
        except ValueError as exc:
            return 400, {"ok": False, "message": str(exc)}
        except KeyError as exc:
            return 404, {"ok": False, "message": str(exc)}
        return 200, {"ok": True, "sku": item["sku"], "item": item, "todo": tracker.todos(refresh=False)}
    if path.startswith("/api/tracker/item/") and path.endswith("/advance") and method in {"POST", "PATCH"}:
        sku = path[len("/api/tracker/item/"):-len("/advance")]
        try:
            item = tracker.advance(sku, (body or {}).get("action"), who=str((body or {}).get("who") or "dashboard"))
        except KeyError:
            return 404, {"ok": False, "message": "Unknown item."}
        except ValueError as exc:
            return 400, {"ok": False, "message": str(exc)}
        return 200, {"ok": True, "sku": item["sku"], "item": item, "todo": tracker.todos(refresh=False)}
    if path.startswith("/api/tracker/item/"):
        sku = path.split("/api/tracker/item/", 1)[-1]
        if method == "GET":
            item = tracker.get(sku)
            if not item:
                return 404, {"ok": False, "message": "Unknown item."}
            return 200, {"ok": True, "item": item}
        if method in {"PATCH", "POST"}:
            try:
                item = tracker.upsert(body or {}, sku=sku)
            except KeyError:
                return 404, {"ok": False, "message": "Unknown item."}
            return 200, {"ok": True, "sku": item["sku"], "item": item}
    return 404, {"ok": False, "message": "not found"}



_PRICER_RUN: dict = {"running": False, "started": "", "finished": "", "error": ""}


def _pricer_bg(fetch: bool, skus: list | None) -> None:
    from pricer import engine as _pe
    try:
        _pe.price_all(None, allow_network=fetch, include_incoming=True, skus=skus or None)
        _PRICER_RUN["error"] = ""
    except Exception as e:  # never leak paths/secrets, just the type
        _PRICER_RUN["error"] = type(e).__name__
    finally:
        _PRICER_RUN["running"] = False
        _PRICER_RUN["finished"] = _fmt(_now())


def handle_pricer(method: str, path: str, body: dict) -> tuple[int, dict]:
    """Shoe pricer (advice only: never lists, messages buyers/sellers or buys)."""
    from pricer import ebay as _pb, engine as _pe
    if path == "/api/pricer/report" and method == "GET":
        rep = _pe.load_report()
        for it in rep.get("items") or []:
            it.pop("comps_all", None)
        rep["run"] = dict(_PRICER_RUN)
        rep["backoff"] = {k: v for k, v in _pb.backoff_state().items() if k != "until_ts"}
        return 200, rep
    if path == "/api/pricer/run" and method == "POST":
        if _PRICER_RUN["running"]:
            return 200, {"ok": True, "message": "A pricing run is already going.", "run": dict(_PRICER_RUN)}
        skus = [str(x) for x in (body.get("skus") or []) if x][:60]
        _PRICER_RUN.update(running=True, started=_fmt(_now()), finished="", error="")
        threading.Thread(target=_pricer_bg, args=(bool(body.get("fetch", True)), skus), daemon=True).start()
        return 200, {"ok": True, "message": "Pricing started. eBay is checked slowly (about 10 s per search).", "run": dict(_PRICER_RUN)}
    if path == "/api/pricer/offer" and method == "POST":
        try:
            amount = float(body.get("amount"))
        except (TypeError, ValueError):
            return 400, {"ok": False, "message": "Enter the offer amount."}
        sku = str(body.get("sku") or "").strip()
        item = _pe.find_item(sku) if sku else None
        if sku and item is None:
            return 404, {"ok": False, "message": "Unknown item."}
        lp = body.get("list_price")
        r = _pe.advise_offer(amount, item, title=str(body.get("title") or ""),
                             list_price=float(lp) if lp not in (None, "") else None, allow_network=False)
        return 200, {"ok": True, **r}
    return 404, {"ok": False, "message": "not found"}


def handle_tunnel(path: str) -> tuple[int, dict]:
    try:
        import app_tunnel
    except ImportError:
        # Portfolio build: the optional Cloudflare phone-link helper is not included.
        if path == "/api/tunnel/status":
            return 200, {"ok": True, "installed": False, "running": False, "url": "",
                         "message": "Phone link is not included in this build."}
        return 200, {"ok": False, "message": "Phone link is not included in this build."}
    if path == "/api/tunnel/status":
        return 200, {"ok": True, **app_tunnel.status()}
    if path == "/api/tunnel/start":
        return 200, app_tunnel.start()
    if path == "/api/tunnel/stop":
        return 200, app_tunnel.stop()
    if path == "/api/tunnel/install":
        return 200, app_tunnel.install_helper()
    return 404, {"ok": False, "message": "not found"}



def request_is_local(client_ip: str, headers) -> bool:
    """True only for a browser on this computer. Cloudflare (and any other
    reverse proxy) forwards to 127.0.0.1, so forwarded headers mean remote."""
    try:
        items = headers.items()
    except Exception:
        items = []
    hl = {str(k).lower(): str(v or "") for k, v in items}
    if hl.get("cf-connecting-ip") or hl.get("cf-ray") or hl.get("cf-visitor"):
        return False
    if (hl.get("x-forwarded-for") or "").strip():
        return False
    if (hl.get("x-forwarded-proto") or "").lower() == "https":
        return False
    return (client_ip or "") in {"127.0.0.1", "::1", "localhost"}



def _laptop_mode_status() -> dict:
    try:
        import laptop_mode
        return laptop_mode.status()
    except Exception:
        return {"enabled": False, "toasts": True, "quiet": False, "max_open": 4}


def handle_laptop_mode(method: str, body: dict | None = None) -> tuple[int, dict]:
    """Instant settings write. Does not start or stop the finder."""
    try:
        import laptop_mode
    except Exception as exc:
        return 500, {"ok": False, "message": "Laptop mode is unavailable.", "error": type(exc).__name__}
    if method == "GET":
        st = laptop_mode.status()
        return 200, {"ok": True, "laptop_mode": st, **st}
    st = laptop_mode.patch_settings(body or {})
    on = bool(st.get("enabled"))
    msg = "Laptop mode is on." if on else "Laptop mode is off."
    return 200, {"ok": True, "message": msg, "laptop_mode": st, **st}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        # Do not write request lines that might contain secrets to stderr.
        LOGS.mkdir(parents=True, exist_ok=True)
        try:
            with (LOGS / "dashboard.log").open("a", encoding="utf-8") as f:
                f.write(f"{_fmt(_now())} {self.address_string()} {fmt % args}\n")
        except OSError:
            pass

    def _send(self, code: int, body: bytes, content_type: str, extra: list[tuple[str, str]] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra or []:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict, extra: list[tuple[str, str]] | None = None) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, raw, "application/json; charset=utf-8", extra)

    def _is_local(self) -> bool:
        return request_is_local(self.client_address[0], self.headers)

    def _secure(self) -> bool:
        return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

    def _authed(self) -> bool:
        import app_auth
        if not app_auth.pin_is_set():
            return self._is_local()
        return app_auth.authorized(self.headers.get("Cookie") or "", True)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/auth/"):
            code, obj, cookie = handle_auth(path, {}, self.headers.get("Cookie") or "", self._is_local(), self._secure())
            extra = [("Set-Cookie", cookie)] if cookie else None
            self._json(code, obj, extra)
            return
        if path.startswith("/api/"):
            if not self._authed():
                self._json(401, {"ok": False, "message": "PIN required."})
                return
            if path == "/api/status":
                self._json(200, status_payload())
                return
            if path == "/api/changelog":
                self._json(200, changelog.public_payload())
                return
            if path == "/api/laptop-mode":
                code, obj = handle_laptop_mode("GET")
                self._json(code, obj)
                return
            if path in ("/api/tracker/items", "/api/tracker/stats", "/api/tracker/todo") or path.startswith("/api/tracker/item/"):
                code, obj = handle_tracker("GET", path, {})
                self._json(code, obj)
                return
            if path == "/api/tunnel/status":
                code, obj = handle_tunnel(path)
                self._json(code, obj)
                return
            if path.startswith("/api/pricer/"):
                code, obj = handle_pricer("GET", path, {})
                self._json(code, obj)
                return
            self._send(404, b"not found", "text/plain")
            return
        rel = "index.html" if path in ("/", "/index.html") else path
        fp = _web_file(rel)
        if fp is None:
            self._send(404, b"not found", "text/plain")
            return
        body = fp.read_bytes()
        ctype = MIME.get(fp.suffix.lower(), "application/octet-stream")
        cache = "no-store" if fp.suffix.lower() in {".html", ".js", ".css", ".webmanifest"} else "public, max-age=86400"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            n = 0
        if n <= 0 or n > 8000:
            return {}
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw.decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        except (ValueError, UnicodeError):
            return {}

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        body = self._read_json()
        if path.startswith("/api/auth/"):
            code, obj, cookie = handle_auth(path, body, self.headers.get("Cookie") or "", self._is_local(), self._secure())
            extra = [("Set-Cookie", cookie)] if cookie else None
            self._json(code, obj, extra)
            return
        if not self._authed():
            self._json(401, {"ok": False, "message": "PIN required."})
            return
        if path == "/api/checkout":
            self._json(200, do_checkout(str(body.get("url") or ""), str(body.get("id") or "")))
            return
        if path.startswith("/api/tracker/"):
            if path.endswith("/advance") or path in {"/api/tracker/event", "/api/tracker/from-find", "/api/tracker/items"}:
                method = "POST"
            elif path.startswith("/api/tracker/item/"):
                method = "PATCH"
            else:
                method = "POST"
            code, obj = handle_tracker(method, path, body)
            self._json(code, obj)
            return
        if path.startswith("/api/tunnel/"):
            code, obj = handle_tunnel(path)
            self._json(code, obj)
            return
        if path.startswith("/api/pricer/"):
            code, obj = handle_pricer("POST", path, body)
            self._json(code, obj)
            return
        if path in ("/api/laptop-mode", "/api/laptop-mode/toggle"):
            if path.endswith("/toggle"):
                body = {**(body or {}), "toggle": True}
            code, obj = handle_laptop_mode("POST", body or {})
            self._json(code, obj)
            return
        actions = {
            "/api/start": "start",
            "/api/stop": "stop",
            "/api/pause": "pause",
            "/api/resume": "resume",
            "/api/restart": "restart",
        }
        name = actions.get(path)
        if not name:
            self._send(404, b"not found", "text/plain")
            return
        self._json(200, do_action(name))


def tunnel_disabled() -> bool:
    """2026.12.15-1: VINTED_NO_TUNNEL=1 (set on the Pi) keeps the phone link off on that device, so a
    second copy of the app never opens its own tunnel or posts a new phone link to Discord."""
    return (os.environ.get("VINTED_NO_TUNNEL") or "").strip().lower() in {"1", "true", "yes", "on"}


def _tunnel_watch_loop() -> None:
    """Keep the phone link up after sleep/wake even if the supervisor is busy."""
    while True:
        time.sleep(45)
        if tunnel_disabled():
            continue
        try:
            import app_tunnel
            app_tunnel.ensure()
        except Exception:
            pass


def already_running() -> bool:
    pid = _pid_alive(DASH_PID, "dashboard.py")
    return bool(pid and pid != os.getpid())


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    try:
        import instance_lock
        if not instance_lock.hold("dashboard", DATA):
            return 0
    except Exception:
        pass
    if already_running():
        return 0
    DASH_PID.write_text(str(os.getpid()) + "\n", encoding="utf-8")
    try:
        import tracker
        tracker.seed_from_purchases()
        tracker.refresh_from_notes(persist=True)
    except Exception:
        pass
    try:
        import win_idle
        win_idle.set_below_normal()
    except Exception:
        pass
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=_tunnel_watch_loop, name="tunnel-watch", daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if DASH_PID.exists() and DASH_PID.read_text(encoding="utf-8").strip() == str(os.getpid()):
                DASH_PID.unlink()
        except OSError:
            pass
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
