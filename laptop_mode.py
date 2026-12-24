#!/usr/bin/env python3
"""Laptop mode: Windows toasts and tiled Vinted listing windows when a find is posted.

Never clicks Buy, never messages sellers, and never prints secrets.
Settings live in data/laptop_mode.json (deploys do not overwrite data\\).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SETTINGS_PATH = DATA / "laptop_mode.json"
WINDOWS_PATH = DATA / "laptop_mode_windows.json"
SCRIPT = ROOT / "laptop_mode_win.ps1"

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "toasts": True,
    "quiet": False,
    "max_open": 4,
}

# Only real Vinted UK item pages may be opened or used as a toast click target.
ITEM_URL_RE = re.compile(
    r"^https://(?:www\.)?vinted\.co\.uk/items/\d+(?:-[A-Za-z0-9_-]+)?(?:[/?#].*)?$",
    re.I,
)
CHANNEL_LABELS = {
    "approved": "approvals",
    "approvals": "approvals",
    "uncertain": "uncertain",
    "check": "uncertain",
}

_LOCK = threading.Lock()
_STATE_LOCK = threading.Lock()
CREATE_NO_WINDOW = 0x08000000


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="lm-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_settings() -> dict[str, Any]:
    out = dict(DEFAULTS)
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(raw, dict):
        return out
    if "enabled" in raw:
        out["enabled"] = bool(raw["enabled"])
    if "toasts" in raw:
        out["toasts"] = bool(raw["toasts"])
    if "quiet" in raw:
        out["quiet"] = bool(raw["quiet"])
    if "max_open" in raw:
        try:
            n = int(raw["max_open"])
            out["max_open"] = max(2, min(8, n))
        except (TypeError, ValueError):
            pass
    return out


def save_settings(settings: dict[str, Any]) -> dict[str, Any]:
    current = load_settings()
    if "enabled" in settings:
        current["enabled"] = bool(settings["enabled"])
    if "toasts" in settings:
        current["toasts"] = bool(settings["toasts"])
    if "quiet" in settings:
        current["quiet"] = bool(settings["quiet"])
    if "max_open" in settings:
        try:
            current["max_open"] = max(2, min(8, int(settings["max_open"])))
        except (TypeError, ValueError):
            pass
    with _STATE_LOCK:
        _atomic_write(SETTINGS_PATH, json.dumps(current, indent=2) + "\n")
    return current


def toggle() -> dict[str, Any]:
    current = load_settings()
    return save_settings({"enabled": not current["enabled"]})


def status() -> dict[str, Any]:
    s = load_settings()
    return {
        "enabled": bool(s["enabled"]),
        "toasts": bool(s["toasts"]),
        "quiet": bool(s["quiet"]),
        "max_open": int(s["max_open"]),
    }


def patch_settings(body: dict[str, Any] | None) -> dict[str, Any]:
    body = body or {}
    if body.get("toggle") is True:
        return toggle()
    patch: dict[str, Any] = {}
    for key in ("enabled", "toasts", "quiet", "max_open"):
        if key in body:
            patch[key] = body[key]
    if not patch:
        return load_settings()
    return save_settings(patch)


def listing_open_url(row: dict[str, Any] | None, url: str = "") -> str:
    """Return a safe Vinted item URL, or '' if the value is not a listing page."""
    raw = ""
    if row:
        lid = str(row.get("id") or row.get("listing_id") or "").strip()
        if lid.isdigit():
            raw = f"https://www.vinted.co.uk/items/{lid}"
        if not raw:
            raw = str(row.get("url") or "").strip()
    if not raw:
        raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
    except ValueError:
        return ""
    if parsed.scheme != "https" or parsed.netloc.lower() not in {"www.vinted.co.uk", "vinted.co.uk"}:
        return ""
    if not ITEM_URL_RE.match(raw.split("#", 1)[0]):
        # Allow a bare /items/<id> even if extra query is odd; still reject non-items.
        m = re.match(r"^https://(?:www\.)?vinted\.co\.uk/items/(\d+)", raw, re.I)
        if not m:
            return ""
        return f"https://www.vinted.co.uk/items/{m.group(1)}"
    m = re.search(r"/items/(\d+)", raw, re.I)
    return f"https://www.vinted.co.uk/items/{m.group(1)}" if m else ""


def rating_label(row: dict[str, Any] | None, channel: str = "") -> str:
    row = row or {}
    word = ""
    try:
        import notify
        word = str(notify.tier_word(row) or "")
    except Exception:
        word = str(row.get("verdict") or "")
    w = word.upper()
    if w.startswith("INSTA"):
        return "INSTABUY"
    if w.startswith("OFFER"):
        return "OFFER"
    if w.startswith("BUY"):
        return "BUY"
    v = str(row.get("verdict") or "").upper()
    if v.startswith("INSTA"):
        return "INSTABUY"
    if v.startswith("OFFER"):
        return "OFFER"
    if v.startswith("BUY"):
        return "BUY"
    if channel in {"uncertain", "check"} or v.startswith("UNCERTAIN") or v.startswith("CHECK") or row.get("check_model"):
        return "check"
    return "check"


def channel_label(channel: str = "") -> str:
    key = str(channel or "").strip().lower()
    return CHANNEL_LABELS.get(key, key or "approvals")


def format_all_in(row: dict[str, Any] | None) -> str:
    row = row or {}
    value = None
    try:
        import notify
        value = notify.all_in_price(row)
    except Exception:
        value = None
    if value is None:
        for key in ("all_in", "all_in_cost", "total_cost", "price"):
            raw = row.get(key)
            if raw not in (None, ""):
                try:
                    value = float(raw)
                    break
                except (TypeError, ValueError):
                    continue
    if value is None:
        return ""
    if abs(value - round(value)) < 0.005:
        return f"£{value:.0f}"
    return f"£{value:.2f}"


def should_sound(rating: str, quiet: bool) -> bool:
    if quiet:
        return False
    return str(rating or "").upper() in {"BUY", "INSTABUY"}


def toast_lines(row: dict[str, Any], channel: str = "", settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or load_settings()
    rating = rating_label(row, channel)
    title_src = str(row.get("title") or row.get("matched_model") or row.get("model") or "Vinted find").strip()
    if len(title_src) > 80:
        title_src = title_src[:77] + "…"
    all_in = format_all_in(row)
    ch = channel_label(channel)
    title = f"{rating} · {title_src}"
    parts = []
    if all_in:
        parts.append(f"{all_in} all-in")
    parts.append(ch)
    body = " · ".join(parts)
    return {
        "title": title,
        "body": body,
        "url": listing_open_url(row),
        "rating": rating,
        "channel": ch,
        "all_in": all_in,
        "sound": should_sound(rating, bool(settings.get("quiet"))),
    }


def quadrants(x: int, y: int, w: int, h: int, gap: int = 8) -> list[dict[str, int]]:
    """Four tiles over the work area (primary monitor, taskbar excluded)."""
    w = max(200, int(w))
    h = max(200, int(h))
    x, y, gap = int(x), int(y), max(0, int(gap))
    hw, hh = (w - gap) // 2, (h - gap) // 2
    return [
        {"x": x, "y": y, "w": hw, "h": hh, "tile": 0},
        {"x": x + hw + gap, "y": y, "w": w - hw - gap, "h": hh, "tile": 1},
        {"x": x, "y": y + hh + gap, "w": hw, "h": h - hh - gap, "tile": 2},
        {"x": x + hw + gap, "y": y + hh + gap, "w": w - hw - gap, "h": h - hh - gap, "tile": 3},
    ]


def window_was_moved(win: dict[str, Any], tolerance: int = 48) -> bool:
    if win.get("moved"):
        return True
    try:
        dx = abs(int(win.get("x", 0)) - int(win.get("tile_x", win.get("x", 0))))
        dy = abs(int(win.get("y", 0)) - int(win.get("tile_y", win.get("y", 0))))
        dw = abs(int(win.get("w", 0)) - int(win.get("tile_w", win.get("w", 0))))
        dh = abs(int(win.get("h", 0)) - int(win.get("tile_h", win.get("h", 0))))
    except (TypeError, ValueError):
        return False
    return dx > tolerance or dy > tolerance or dw > tolerance * 2 or dh > tolerance * 2


def choose_close(
    windows: list[dict[str, Any]],
    *,
    foreground_hwnd: int | None = None,
    max_open: int = 4,
) -> dict[str, Any] | None:
    """Oldest open window that is safe to close. Never the foreground window."""
    alive = [w for w in windows if w.get("alive", True) and w.get("hwnd")]
    if len(alive) < max_open:
        return None
    fg = int(foreground_hwnd or 0)

    def _hwnd(w: dict[str, Any]) -> int:
        try:
            return int(w.get("hwnd") or 0)
        except (TypeError, ValueError):
            return 0

    candidates = [w for w in alive if _hwnd(w) and _hwnd(w) != fg]
    if not candidates:
        return None
    unmoved = [w for w in candidates if not window_was_moved(w)]
    pool = unmoved or candidates
    pool.sort(key=lambda w: float(w.get("opened_ts") or 0))
    return pool[0]


def pick_tile(windows: list[dict[str, Any]], closing: dict[str, Any] | None = None) -> int:
    used = set()
    close_hwnd = 0
    if closing:
        try:
            close_hwnd = int(closing.get("hwnd") or 0)
        except (TypeError, ValueError):
            close_hwnd = 0
    for w in windows:
        if not w.get("alive", True):
            continue
        try:
            hwnd = int(w.get("hwnd") or 0)
        except (TypeError, ValueError):
            continue
        if not hwnd or hwnd == close_hwnd:
            continue
        try:
            used.add(int(w.get("tile", -1)))
        except (TypeError, ValueError):
            pass
    for i in range(4):
        if i not in used:
            return i
    if closing and closing.get("tile") in range(4):
        return int(closing["tile"])
    return 0


def load_windows() -> list[dict[str, Any]]:
    try:
        raw = json.loads(WINDOWS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(raw, dict):
        rows = raw.get("windows") or []
    elif isinstance(raw, list):
        rows = raw
    else:
        return []
    return [r for r in rows if isinstance(r, dict)]


def save_windows(windows: list[dict[str, Any]]) -> None:
    payload = {"windows": windows}
    _atomic_write(WINDOWS_PATH, json.dumps(payload, indent=2) + "\n")


def _run_job(job: dict[str, Any], timeout: float = 8.0) -> dict[str, Any]:
    if sys.platform != "win32" or not SCRIPT.exists():
        return {"ok": False, "error": "not-windows"}
    DATA.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="lm-job-", suffix=".json", dir=str(DATA))
    path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(job, f)
        creation = CREATE_NO_WINDOW if sys.platform == "win32" else 0
        r = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(SCRIPT),
                "-Job",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creation,
        )
        out = (r.stdout or "").strip()
        if not out:
            return {"ok": False, "error": "no-output", "code": r.returncode}
        try:
            data = json.loads(out.splitlines()[-1])
        except ValueError:
            return {"ok": False, "error": "bad-output", "code": r.returncode}
        return data if isinstance(data, dict) else {"ok": False, "error": "bad-output"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timeout"}
    except Exception as exc:
        return {"ok": False, "error": type(exc).__name__}
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def _sync_tracked(windows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int | None]:
    hwnds = []
    for w in windows:
        try:
            hwnds.append(int(w.get("hwnd") or 0))
        except (TypeError, ValueError):
            continue
    hwnds = [h for h in hwnds if h]
    if not hwnds:
        return [w for w in windows if False], None
    info = _run_job({"action": "enum", "hwnds": hwnds}, timeout=6.0)
    if not info.get("ok"):
        return windows, None
    found = {}
    for rec in info.get("windows") or []:
        try:
            found[int(rec.get("hwnd") or 0)] = rec
        except (TypeError, ValueError):
            continue
    fg = info.get("foreground")
    try:
        fg_i = int(fg) if fg is not None else None
    except (TypeError, ValueError):
        fg_i = None
    out: list[dict[str, Any]] = []
    for w in windows:
        try:
            hwnd = int(w.get("hwnd") or 0)
        except (TypeError, ValueError):
            continue
        rec = found.get(hwnd)
        if not rec or not rec.get("alive"):
            continue
        updated = dict(w)
        updated["alive"] = True
        for key in ("x", "y", "w", "h"):
            if rec.get(key) is not None:
                updated[key] = rec[key]
        updated["foreground"] = bool(rec.get("fg") or (fg_i and hwnd == fg_i))
        if window_was_moved(updated):
            updated["moved"] = True
        out.append(updated)
    return out, fg_i


def _show_toast(payload: dict[str, Any]) -> dict[str, Any]:
    url = payload.get("url") or "http://127.0.0.1:8765/#finder"
    return _run_job(
        {
            "action": "toast",
            "title": payload.get("title") or "Finder",
            "body": payload.get("body") or "",
            "url": url,
            "sound": bool(payload.get("sound")),
        },
        timeout=8.0,
    )


def _open_listing(row: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    url = listing_open_url(row)
    if not url:
        return {"ok": False, "error": "no-url"}
    area = _run_job({"action": "workarea"}, timeout=6.0)
    if area.get("ok"):
        tiles = quadrants(int(area["x"]), int(area["y"]), int(area["w"]), int(area["h"]))
    else:
        tiles = quadrants(0, 0, 1920, 1040)
    with _LOCK:
        windows, fg = _sync_tracked(load_windows())
        max_open = int(settings.get("max_open") or 4)
        closing = choose_close(windows, foreground_hwnd=fg, max_open=max_open)
        if closing:
            closed = _run_job({"action": "close", "hwnd": int(closing["hwnd"])}, timeout=6.0)
            if closed.get("ok"):
                windows = [w for w in windows if int(w.get("hwnd") or 0) != int(closing["hwnd"])]
            elif closed.get("error") == "busy":
                # Foreground since we looked; try the next oldest instead, never the busy one.
                closing = choose_close(
                    [w for w in windows if int(w.get("hwnd") or 0) != int(closing["hwnd"])] + [closing],
                    foreground_hwnd=int(closing["hwnd"]),
                    max_open=max_open,
                )
                if closing and int(closing.get("hwnd") or 0) != fg:
                    closed = _run_job({"action": "close", "hwnd": int(closing["hwnd"])}, timeout=6.0)
                    if closed.get("ok"):
                        windows = [w for w in windows if int(w.get("hwnd") or 0) != int(closing["hwnd"])]
                    else:
                        closing = None
                else:
                    closing = None
            else:
                closing = None
        tile_i = pick_tile(windows, closing)
        tile = tiles[tile_i]
        ignore = [int(w.get("hwnd") or 0) for w in windows if w.get("hwnd")]
        opened = _run_job(
            {
                "action": "open",
                "url": url,
                "x": tile["x"],
                "y": tile["y"],
                "w": tile["w"],
                "h": tile["h"],
                "ignore_hwnds": ignore,
            },
            timeout=12.0,
        )
        if opened.get("ok") and opened.get("hwnd"):
            windows.append(
                {
                    "hwnd": int(opened["hwnd"]),
                    "url": url,
                    "opened_ts": time.time(),
                    "tile": tile_i,
                    "x": tile["x"],
                    "y": tile["y"],
                    "w": tile["w"],
                    "h": tile["h"],
                    "tile_x": tile["x"],
                    "tile_y": tile["y"],
                    "tile_w": tile["w"],
                    "tile_h": tile["h"],
                    "alive": True,
                    "moved": False,
                }
            )
            save_windows(windows)
        return opened


def _handle_find(row: dict[str, Any], channel: str) -> None:
    settings = load_settings()
    payload = toast_lines(row, channel, settings)
    if settings.get("toasts"):
        _show_toast(payload)
    if settings.get("enabled"):
        _open_listing(row, settings)


def on_find(row: dict[str, Any] | None, channel: str = "approved", *, background: bool = True) -> None:
    """Hook called after a find is posted to Discord. Never raises to the caller."""
    if not row or not isinstance(row, dict):
        return
    settings = load_settings()
    if not settings.get("toasts") and not settings.get("enabled"):
        return
    def _run() -> None:
        try:
            _handle_find(row, channel)
        except Exception:
            return
    if background:
        threading.Thread(target=_run, name="laptop-mode", daemon=True).start()
        return
    _run()


def test_toast() -> dict[str, Any]:
    """Show one test pop-up. Clicking it opens the Finder tab, not a listing."""
    payload = {
        "title": "TEST · Laptop pop-up",
        "body": "Toasts are on. This is a test — no listing was opened.",
        "url": "http://127.0.0.1:8765/#finder",
        "sound": not bool(load_settings().get("quiet")),
    }
    result = _show_toast(payload)
    result["title"] = payload["title"]
    result["body"] = payload["body"]
    return result


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        print("Usage: laptop_mode.py --status | --toggle | --test-toast")
        return 0
    cmd = args[0]
    if cmd == "--status":
        print(json.dumps(status()))
        return 0
    if cmd == "--toggle":
        print(json.dumps(toggle()))
        return 0
    if cmd == "--test-toast":
        result = test_toast()
        # Do not dump unexpected fields; keep this to ok/error.
        print(json.dumps({"ok": bool(result.get("ok")), "error": result.get("error") or ""}))
        return 0 if result.get("ok") else 1
    print("Usage: laptop_mode.py --status | --toggle | --test-toast")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
