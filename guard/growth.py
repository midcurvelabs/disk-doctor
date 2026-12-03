"""What is eating the disk: the largest files changed in the last minutes, and who holds them open (3 Dec 2026).

Why: on 3 Dec a session's shell loop appended a .txt file to itself (`cat *.txt >> out.txt` with the output inside the
glob). It reached 46 GB in 10 minutes and the disk went from 17.6 to 1.4 GB free. The guard saw the drop but could only
name the biggest memory group, so finding the file took a manual search.

This module only LOOKS. It never deletes, truncates, moves or stops anything: the guard stays notify-only for this. It
runs only when disk_guard.record() reports the fast disk drop (disk_drop_gb in jump_window_min), at most once per check.

  scan(cfg)        -> {"t", "at", "window_min", "min_mb", "roots", "files": [...], "timed_out", "took_s"}
  carry(prev, cfg) -> the previous scan while it is fresh and its files still exist (what the 20 s tick keeps showing)
  text(g)          -> one sentence for the notification and the status line

Each file row: path, size_gb, age_s (since last write), holders [{pid, command}], session (title of the Claude session
above a holder, or None), grew_gb and since_s when the previous scan saw the same path.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

GB = 1024 ** 3
DEFAULT_ROOTS = ["~/Documents", "~/Downloads"]
# folders with huge file counts and no runaway output (measured 3 Dec: ~/Documents scan 16 s -> 6 s with these)
PRUNE = ("node_modules", ".git", ".next", ".venv")
TOP = 3                                  # rows kept in status.json; the line and the notification show the first


def roots(cfg: dict) -> list[str]:
    out = []
    for r in cfg.get("growth_roots") or DEFAULT_ROOTS:
        p = os.path.expanduser(str(r))
        if os.path.isdir(p):
            out.append(p)
    return out


def _find(root: str, window_min: int, min_bytes: int, deadline: float, found: list, flags: dict) -> None:
    """One `find` per root, read until it ends or the deadline passes (then killed): what it printed so far counts.
    -xdev keeps it off other volumes (the SanDisk symlinks under ~/Documents are not followed anyway)."""
    skip = [x for n in PRUNE for x in ("-o", "-name", n)][1:]
    cmd = ["/usr/bin/find", root, "-xdev", "(", *skip, ")", "-prune", "-o", "-type", "f",
           "-mmin", f"-{max(1, int(window_min))}", "-size", f"+{int(min_bytes)}c", "-print0"]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return
    timer = threading.Timer(max(0.1, deadline - time.time()), lambda: (flags.update(timed_out=True), proc.kill()))
    timer.start()
    try:
        data = proc.stdout.read()
    finally:
        timer.cancel()
        proc.wait()
        proc.stdout.close()
    found.extend(os.fsdecode(p) for p in data.split(b"\0") if p)


def holders(path: str, timeout: float = 4.0) -> list[dict]:
    """Processes with the file open (lsof). Empty when nothing holds it (the writer already ended) or lsof is slow."""
    try:
        out = subprocess.run(["/usr/sbin/lsof", "-w", "-F", "pcf", "--", path], capture_output=True, text=True,
                             errors="replace", timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    rows, cur = [], None
    for line in out.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            cur = {"pid": int(line[1:]), "command": ""}
            rows.append(cur)
        elif line.startswith("c") and cur is not None:
            cur["command"] = line[1:]
    seen, uniq = set(), []
    for r in rows:
        if r["pid"] not in seen:
            seen.add(r["pid"])
            uniq.append(r)
    return uniq


def owner_session(pid: int, sessions: list[dict], parents: dict[int, int] | None = None) -> str | None:
    """Title of the live Claude session above pid, by walking parent pids. `parents` maps pid -> ppid (read from ps when
    not given). None when the process is not under a known session."""
    if not sessions:
        return None
    if parents is None:
        parents = {}
        try:
            ps = subprocess.run(["/bin/ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        for line in ps.splitlines():
            a = line.split()
            if len(a) == 2 and a[0].isdigit() and a[1].isdigit():
                parents[int(a[0])] = int(a[1])
    by_pid = {s["pid"]: s.get("title") or "untitled" for s in sessions}
    cur, seen = pid, set()
    while cur > 1 and cur not in seen:
        if cur in by_pid:
            return by_pid[cur]
        seen.add(cur)
        cur = parents.get(cur, 0)
    return None


def scan(cfg: dict, sessions: list[dict] | None = None, prev: dict | None = None) -> dict:
    """Largest recently changed files under growth_roots (default ~/Documents and ~/Downloads), bounded by
    growth_budget_s (default 15). Reads only."""
    t0 = time.time()
    window = int(cfg.get("jump_window_min", 10))
    min_bytes = int(float(cfg.get("growth_min_mb", 500)) * 1024 * 1024)
    budget = float(cfg.get("growth_budget_s", 15))
    rs = roots(cfg)
    found: list[str] = []
    flags = {"timed_out": False}
    threads = [threading.Thread(target=_find, args=(r, window, min_bytes, t0 + budget, found, flags), daemon=True)
               for r in rs]
    for th in threads:
        th.start()
    for th in threads:
        th.join(max(0.1, t0 + budget + 2 - time.time()))
    rows = []
    for p in set(found):
        try:
            st = os.stat(p)
        except OSError:
            continue
        rows.append({"path": p, "size_gb": round(st.st_size / GB, 2), "age_s": max(0, int(time.time() - st.st_mtime)),
                     "_bytes": st.st_size})
    rows.sort(key=lambda r: r["_bytes"], reverse=True)
    rows = rows[:TOP]
    before = {f["path"]: f for f in (prev or {}).get("files", [])}
    parents = None
    for r in rows:
        r["holders"] = holders(r["path"]) if time.time() < t0 + budget + 8 else []
        r["session"] = None
        for h in r["holders"]:
            r["session"] = owner_session(h["pid"], sessions or [], parents)
            if r["session"]:
                break
        old = before.get(r["path"])
        if old and prev.get("t") and old.get("_bytes") is not None:
            r["grew_gb"] = round((r["_bytes"] - old["_bytes"]) / GB, 2)
            r["since_s"] = int(time.time() - prev["t"])
    return {"t": round(time.time(), 1), "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "window_min": window, "min_mb": cfg.get("growth_min_mb", 500), "roots": rs, "files": rows,
            "timed_out": flags["timed_out"], "took_s": round(time.time() - t0, 1)}


def carry(prev: dict | None, cfg: dict) -> dict | None:
    """The last scan, for the 20 s tick and for checks that saw no new drop: kept growth_keep_min (default 30) minutes,
    with the files that no longer exist dropped and the sizes read again. None when nothing is left to show."""
    if not prev or not prev.get("t"):
        return None
    if time.time() - prev["t"] > float(cfg.get("growth_keep_min", 30)) * 60:
        return None
    files = []
    for f in prev.get("files", []):
        try:
            st = os.stat(f["path"])
        except OSError:
            continue
        files.append({**f, "size_gb": round(st.st_size / GB, 2), "_bytes": st.st_size,
                      "age_s": max(0, int(time.time() - st.st_mtime))})
    if not files:
        return None
    return {**prev, "files": files}


def short_path(path: str, keep: int = 70) -> str:
    home = str(Path.home())
    if path.startswith(home + "/"):
        path = "~" + path[len(home):]
    return path if len(path) <= keep else "..." + path[-(keep - 3):]


def _age(s: int) -> str:
    return f"{s}s ago" if s < 90 else f"{s // 60} min ago"


def text(g: dict | None) -> str:
    """One sentence about the top file. Empty when there is no scan. Says plainly when the scan found nothing."""
    if not g:
        return ""
    files = g.get("files") or []
    if not files:
        where = " and ".join(os.path.basename(r.rstrip("/")) for r in g.get("roots", [])) or "the watched folders"
        tail = " (scan ran out of time)" if g.get("timed_out") else ""
        return (f"no file over {g.get('min_mb', 500)} MB changed in {where} in the last {g.get('window_min', 10)} min"
                f"{tail}; look elsewhere")
    f = files[0]
    out = f"{short_path(f['path'])} is {f['size_gb']:.1f} GB, written {_age(f['age_s'])}"
    if f.get("grew_gb") and f.get("since_s"):
        out += f", +{f['grew_gb']:.1f} GB in {max(1, f['since_s'] // 60)} min"
    hs = f.get("holders") or []
    if hs:
        h = hs[0]
        out += f", held open by {h['command']} (pid {h['pid']})"
        if f.get("session"):
            out += f" in session '{f['session']}'"
    else:
        out += ", no process holds it open now"
    if len(files) > 1:
        out += f" (+{len(files) - 1} more large file{'s' if len(files) > 2 else ''}, see status.json)"
    return out
