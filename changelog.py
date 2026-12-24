#!/usr/bin/env python3
"""Parse CHANGELOG.md, record an applied rollback path, and announce updates.

Never prints webhook URLs, bot tokens, or PINs.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
CHANGELOG_PATH = ROOT / "CHANGELOG.md"
LAST_UPDATE_PATH = ROOT / "data" / "last_update.json"
LONDON = ZoneInfo("Europe/London")

HEADING_RE = re.compile(
    r"^##\s+(?P<version>\S+)\s+[—–-]\s+(?P<when>.+?)\s*$"
)
ROLLBACK_RE = re.compile(r"^Rollback:\s*(.*)$", re.I)


def now_london() -> datetime:
    return datetime.now(LONDON)


def backup_folder_name(backup: str) -> str:
    raw = str(backup or "").strip().replace("/", "\\")
    return raw.rstrip("\\").split("\\")[-1] if raw else ""


def read_text(path: Path | None = None) -> str:
    p = path or CHANGELOG_PATH
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8")


def parse_entries(text: str | None = None) -> list[dict[str, Any]]:
    """Newest-first list of {version, when, bullets, rollback, summary}."""
    raw = text if text is not None else read_text()
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in raw.splitlines():
        m = HEADING_RE.match(line.strip())
        if m:
            if cur:
                entries.append(_finish(cur))
            cur = {
                "version": m.group("version").strip(),
                "when": m.group("when").strip(),
                "bullets": [],
                "rollback": "",
            }
            continue
        if cur is None:
            continue
        rm = ROLLBACK_RE.match(line.strip())
        if rm:
            cur["rollback"] = rm.group(1).strip()
            continue
        if line.strip().startswith("- "):
            cur["bullets"].append(line.strip()[2:].strip())
    if cur:
        entries.append(_finish(cur))
    return entries


def _finish(cur: dict[str, Any]) -> dict[str, Any]:
    bullets = list(cur.get("bullets") or [])
    cur["summary"] = bullets[0] if bullets else ""
    cur["bullets"] = bullets
    return cur


def latest(text: str | None = None) -> dict[str, Any] | None:
    entries = parse_entries(text)
    return entries[0] if entries else None


def latest_version(text: str | None = None) -> str:
    ent = latest(text)
    return str((ent or {}).get("version") or "")


def changelog_unchanged(previous_text: str, current_text: str) -> bool:
    def norm(s: str) -> str:
        return re.sub(r"\s+", "\n", (s or "").strip())
    if not current_text.strip():
        return True
    return norm(previous_text) == norm(current_text)


def public_payload(text: str | None = None) -> dict[str, Any]:
    entries = parse_entries(text)
    top = entries[0] if entries else {}
    return {
        "ok": True,
        "version": top.get("version") or "",
        "when": top.get("when") or "",
        "summary": top.get("summary") or "",
        "entries": [
            {
                "version": e["version"],
                "when": e["when"],
                "bullets": e["bullets"],
                "rollback": e.get("rollback") or "",
                "summary": e.get("summary") or "",
            }
            for e in entries
        ],
    }


def set_rollback(text: str, backup: str) -> str:
    """Fill the newest entry's Rollback line once the update has been applied."""
    name = backup_folder_name(backup)
    if not name:
        return text
    line = f"Rollback: backups\\{name}"
    lines = text.splitlines()
    seen_heading = False
    replaced = False
    out: list[str] = []
    for ln in lines:
        if not seen_heading and HEADING_RE.match(ln.strip()):
            seen_heading = True
            out.append(ln)
            continue
        if seen_heading and not replaced and ROLLBACK_RE.match(ln.strip()):
            out.append(line)
            replaced = True
            continue
        if seen_heading and not replaced and HEADING_RE.match(ln.strip()):
            out.append(line)
            out.append("")
            out.append(ln)
            replaced = True
            continue
        out.append(ln)
    if seen_heading and not replaced:
        inserted = False
        final: list[str] = []
        headings = 0
        for ln in out:
            if HEADING_RE.match(ln.strip()):
                headings += 1
                if headings == 2 and not inserted:
                    final.append(line)
                    final.append("")
                    inserted = True
            final.append(ln)
        if not inserted:
            if final and final[-1].strip():
                final.append("")
            final.append(line)
        out = final
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def record_apply(backup_path: str, changelog_path: Path | None = None,
                 last_update_path: Path | None = None) -> str:
    """Write the rollback folder into the newest changelog entry. Returns the version."""
    path = changelog_path or CHANGELOG_PATH
    text = read_text(path)
    if not text.strip():
        return ""
    updated = set_rollback(text, backup_path)
    if updated != text:
        path.write_text(updated, encoding="utf-8")
    ver = latest_version(updated)
    dest = last_update_path
    if dest is None and path.resolve() == CHANGELOG_PATH.resolve():
        dest = LAST_UPDATE_PATH
    if dest is not None:
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": ver,
                "rollback": backup_folder_name(backup_path),
                "applied_at": now_london().strftime("%Y-%m-%d %H:%M:%S %Z"),
            }
            dest.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
    return ver


def announce_latest(text: str | None = None) -> str:
    """Post a short line to the existing Discord log channel, if configured."""
    ent = latest(text)
    if not ent or not ent.get("version"):
        return "skipped"
    summary = str(ent.get("summary") or "Finder updated").strip()
    if len(summary) > 140:
        summary = summary[:137] + "…"
    msg = f"🛠️ Finder updated: {ent['version']} — {summary}"
    try:
        import notify
        return notify.notify_log(msg)
    except Exception:
        return "skipped"


if __name__ == "__main__":
    import sys
    args = sys.argv[1:]
    if args and args[0] == "version":
        print(latest_version())
    elif args and args[0] == "record" and len(args) >= 2:
        print(record_apply(args[1]))
    elif args and args[0] == "announce":
        print(announce_latest())
    else:
        print(latest_version())
