#!/usr/bin/env python3
"""Waits that report and wake (27 Nov 2026).

Why: a render queue job that the guard held back waited in silence. The LF09 intake sat for 2 h on 27 Nov and the thread
that queued it never woke, because nothing told it or Rik. Two halves:

1. The guard knows who waits. render_queue.sh asks `guard.py can-start heavy --quick` once a job has a free slot and is
   first in its class, so a refusal there means this one job waits on the guard alone. The guard finds the job's ticket
   from the calling process (the queue's bash is a parent of the call), and keeps one file per waiting job in
   <state>/waits/. The 20-second tick and the 2-minute check sweep them: a job that started, finished or was dropped
   leaves an event line in <state>/waits.jsonl. The check sends a macOS notification once a wait passes
   `wait_notify_min`, then every `wait_renotify_min`, saying what waits, why, and the one thing that frees it.

2. A session can wait for one thing without polling: `guard.py wait-for job|file|mount|heavy|pid ...`, started once in
   the background before the turn ends. It is one process that exits when the condition holds, gives up or times out;
   the Claude app wakes the session when it exits. No model runs while it waits. Each waiter registers in
   <state>/waiters/ so Disk Doctor can show who waits on what. The no-poll hooks allow exactly this command.

Exit codes of wait-for: 0 the condition holds, 3 the job gave up or failed or never appeared, 4 timed out,
143 stopped by a signal (it prints where things stand, so the session can start it again once).
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import disk_guard  # noqa: E402

GAVE_UP, TIMED_OUT, STOPPED = 3, 4, 143
SESSION_RE = re.compile(r"\bCLAUDE_CODE_HOST_SESSION_ID=(local_[0-9a-f-]+)")
STALE_S = 600            # a wait file not refreshed for this long: the job now waits on something else (slot, load)


def waits_dir() -> Path:
    return disk_guard.STATE / "waits"


def waiters_dir() -> Path:
    return disk_guard.STATE / "waiters"


def events_path() -> Path:
    return disk_guard.STATE / "waits.jsonl"


def queue_dir() -> Path:
    return Path(os.environ.get("RENDER_QUEUE_DIR", str(disk_guard.QUEUE)))


def queue_history() -> Path:
    return Path(os.environ.get("RENDER_QUEUE_HISTORY", str(Path.home() / "Library/Logs/render-queue.jsonl")))


# ---------------------------------------------------------------- queue tickets
def read_ticket(p: Path) -> dict | None:
    try:
        kv = dict(line.split("=", 1) for line in p.read_text(errors="replace").splitlines() if "=" in line)
    except OSError:
        return None
    kv["ticket"] = p.name
    return kv


def tickets() -> list[dict]:
    q = queue_dir()
    out = []
    for p in sorted(q.glob("[!.]*")) if q.is_dir() else []:
        t = read_ticket(p) if p.is_file() else None
        if t and disk_guard.alive(t.get("pid", "")) and not t.get("label", "").startswith(disk_guard.PAUSE_PREFIX):
            out.append(t)
    return out


def parent_of(pid: int) -> int:
    try:
        return int(subprocess.run(["/bin/ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True,
                                  timeout=5).stdout.strip() or 0)
    except (ValueError, subprocess.SubprocessError, OSError):
        return 0


def caller_ticket(start: int | None = None, depth: int = 5) -> dict | None:
    """The queue ticket whose owner process is this call or one of its parents (render_queue.sh asks from a subshell of
    the bash that owns the ticket). None when the call does not come from a queued job."""
    owners = {}
    for t in tickets():
        try:
            owners[int(t.get("pid", 0))] = t
        except ValueError:
            pass
    if not owners:
        return None
    pid = start or os.getppid()
    for _ in range(depth):
        if pid in owners:
            return owners[pid]
        if pid <= 1:
            break
        pid = parent_of(pid)
    return None


def session_of(pid: str) -> str | None:
    """The Claude session (app id local_...) a process belongs to, from its environment. Own processes only."""
    try:
        out = subprocess.run(["/bin/ps", "-E", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                             timeout=5).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    m = SESSION_RE.search(out)
    return m.group(1) if m else None


# ---------------------------------------------------------------- waits on the guard
def _write(p: Path, doc: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    disk_guard.write_atomic(p, json.dumps(doc))


def _read(p: Path) -> dict | None:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def event(doc: dict) -> None:
    events_path().parent.mkdir(parents=True, exist_ok=True)
    with events_path().open("a") as fh:
        fh.write(json.dumps({"t": int(time.time()), **doc}) + "\n")


def note_wait(t: dict, why: list[str], free_it: str) -> dict:
    """The job of ticket t waits on the guard now. Keeps the first time it was seen."""
    p = waits_dir() / f"{t['ticket']}.json"
    old = _read(p) or {}
    now = int(time.time())
    doc = {"ticket": t["ticket"], "label": t.get("label", "?"), "class": t.get("class", "heavy"),
           "pid": t.get("pid"), "queued": int(t.get("queued") or now), "since": old.get("since", now), "seen": now,
           "why": why, "free_it": free_it, "session": old.get("session") or session_of(t.get("pid", "")),
           "notified": old.get("notified", 0)}
    if not old:
        event({"event": "waiting", "label": doc["label"], "ticket": doc["ticket"], "why": why, "session": doc["session"]})
    _write(p, doc)
    return doc


def note_admitted(t: dict | None) -> None:
    """The guard said yes to ticket t: its wait on the guard is over (the queue may still check load or settle)."""
    if not t:
        return
    p = waits_dir() / f"{t['ticket']}.json"
    doc = _read(p)
    if doc is None:
        return
    event({"event": "admitted", "label": doc["label"], "ticket": doc["ticket"], "waited_s": int(time.time()) - doc["since"],
           "session": doc.get("session")})
    try:
        p.unlink()
    except OSError:
        pass


def sweep() -> list[dict]:
    """Ends waits whose job started, left the queue or stopped asking; returns the jobs still waiting on the guard, longest
    first, with `waited_min`."""
    live = {t["ticket"]: t for t in tickets()}
    out, now = [], time.time()
    for p in sorted(waits_dir().glob("*.json")) if waits_dir().is_dir() else []:
        doc = _read(p)
        if doc is None:
            continue
        t = live.get(doc["ticket"])
        end = None
        if t is None:
            end = "left the queue"
        elif t.get("state") == "running":
            end = "started"
        elif now - doc.get("seen", 0) > STALE_S:
            end = "no longer held by the guard"
        if end:
            event({"event": end, "label": doc["label"], "ticket": doc["ticket"], "waited_s": int(now - doc["since"]),
                   "session": doc.get("session")})
            try:
                p.unlink()
            except OSError:
                pass
            continue
        doc["waited_min"] = round((now - doc["since"]) / 60, 1)
        out.append(doc)
    return sorted(out, key=lambda d: d["since"])


def touch_notified(doc: dict) -> None:
    p = waits_dir() / f"{doc['ticket']}.json"
    cur = _read(p)
    if cur:
        cur["notified"] = int(time.time())
        _write(p, cur)


def stats(since: float) -> dict:
    """Waits on the guard since a time: count and minutes, from the event log (for the before and after report)."""
    n, secs, longest = 0, 0, 0
    try:
        lines = events_path().read_text().splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("t", 0) < since:
            continue
        if e.get("event") == "waiting":
            n += 1
        if "waited_s" in e:
            secs += e["waited_s"]
            longest = max(longest, e["waited_s"])
    return {"waits": n, "wait_min": round(secs / 60), "longest_min": round(longest / 60)}


# ---------------------------------------------------------------- wait-for
class Stop(Exception):
    pass


def _on_signal(signum, _frame):
    raise Stop(signum)


def find_job(target: str) -> dict | None:
    """A live ticket by ticket name, exact label, or a label containing target (the newest such)."""
    rows = tickets()
    for t in rows:
        if target in (t["ticket"], t.get("label")):
            return t
    hits = [t for t in rows if target in t.get("label", "")]
    return hits[-1] if hits else None


def finished(label: str, queued: int) -> dict | None:
    """The queue's history line for a job (label and queue time), or None."""
    try:
        with queue_history().open() as fh:
            lines = fh.readlines()[-400:]
    except OSError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("label") == label and abs(int(row.get("queued") or 0) - queued) <= 2:
            return row
    return None


def admits_heavy() -> tuple[bool, str]:
    cfg = disk_guard.config()
    m = disk_guard.measure(cfg)
    return (not m["blockers"]), ", ".join(m["blockers"])


def wait_for(kind: str, target: str, until: str = "start", timeout_s: float = 12 * 3600, stable_s: float = 0,
             every_s: float = 5, out=print) -> int:
    """Blocks until the condition holds. Prints one line when it ends. See the module text for the exit codes."""
    me = waiters_dir() / f"{os.getpid()}.json"
    started = time.time()
    reg = {"pid": os.getpid(), "kind": kind, "target": target, "until": until, "since": int(started),
           "session": os.environ.get("CLAUDE_CODE_HOST_SESSION_ID"), "beat": int(started)}
    _write(me, reg)
    old = {s: signal.signal(s, _on_signal) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    job, seen_job, last_size, steady_since, status = None, False, None, None, "waiting"

    def mins() -> str:
        return f"{(time.time() - started) / 60:.0f} min"

    try:
        while True:
            now = time.time()
            if kind == "job":
                t = find_job(target) if job is None else next((x for x in tickets() if x["ticket"] == job["ticket"]),
                                                              None)
                if t is not None:
                    job, seen_job = t, True
                    status = f"'{t.get('label')}' {t.get('state', 'waiting')}"
                    if until == "start" and t.get("state") == "running":
                        out(f"wait-for: job '{t.get('label')}' started after {mins()} of waiting.")
                        return 0
                elif seen_job:
                    row = finished(job.get("label", ""), int(job.get("queued") or 0))
                    if row is None:
                        out(f"wait-for: job '{job.get('label')}' left the queue without starting (cancelled or refused) "
                            f"after {mins()}.")
                        return GAVE_UP
                    rc = int(row.get("rc", 1))
                    if until == "start":
                        out(f"wait-for: job '{row['label']}' started and has already finished, exit {rc}.")
                        return 0 if rc == 0 else GAVE_UP
                    took = (int(row.get("ended") or 0) - int(row.get("started") or 0)) / 60
                    out(f"wait-for: job '{row['label']}' finished, exit {rc}, ran {took:.0f} min, waited "
                        f"{(int(row.get('started') or 0) - int(row.get('queued') or 0)) / 60:.0f} min in the queue.")
                    return 0 if rc == 0 else GAVE_UP
                elif now - started > 120:
                    out(f"wait-for: no queued job matches '{target}' (looked for 2 min).")
                    return GAVE_UP
            elif kind == "file":
                p = Path(target).expanduser()
                if p.exists():
                    size = p.stat().st_size if p.is_file() else sum(1 for _ in p.iterdir())
                    if size != last_size:
                        last_size, steady_since = size, now
                    status = f"{p.name} is there ({size} {'bytes' if p.is_file() else 'entries'})"
                    if now - steady_since >= stable_s:
                        out(f"wait-for: {p} is there" + (f" and has not changed for {stable_s:.0f} s" if stable_s else "")
                            + f" (waited {mins()}).")
                        return 0
                else:
                    status = f"{p.name} not there yet"
            elif kind == "mount":
                path = disk_guard.config()["sandisk"] if target in ("sandisk", "") else target
                mounted = disk_guard.mounted_path(path) is not None
                want = until != "gone"
                status = "mounted" if mounted else "not mounted"
                if mounted == want:
                    out(f"wait-for: {path} is {status} (waited {mins()}).")
                    return 0
            elif kind == "heavy":
                ok, why = admits_heavy()
                status = "heavy jobs OK" if ok else f"held: {why}"
                if ok:
                    out(f"wait-for: the guard admits heavy jobs again (waited {mins()}).")
                    return 0
            elif kind == "pid":
                if not disk_guard.alive(target):
                    out(f"wait-for: process {target} has ended (waited {mins()}).")
                    return 0
                status = f"process {target} running"
            else:
                out(f"wait-for: unknown kind '{kind}' (job, file, mount, heavy, pid).")
                return 2
            if now - started >= timeout_s:
                out(f"wait-for: timed out after {mins()}; last seen: {status}.")
                return TIMED_OUT
            reg.update(beat=int(now), status=status)
            _write(me, reg)
            time.sleep(every_s)
    except Stop as s:
        out(f"wait-for: stopped by signal {s.args[0]} after {mins()}; last seen: {status}. The condition is not met "
            "yet: start the same wait-for once more in the background.")
        return STOPPED
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        try:
            me.unlink()
        except OSError:
            pass


def waiters() -> list[dict]:
    """Live wait-for processes (dead ones are removed)."""
    out = []
    for p in sorted(waiters_dir().glob("*.json")) if waiters_dir().is_dir() else []:
        doc = _read(p)
        if doc is None or not disk_guard.alive(str(doc.get("pid", ""))):
            try:
                p.unlink()
            except OSError:
                pass
            continue
        doc["waited_min"] = round((time.time() - doc["since"]) / 60, 1)
        out.append(doc)
    return out


def parse_duration(text: str) -> float:
    """'90' (minutes), '45m', '2h', '30s' to seconds."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smh]?)\s*", text or "")
    if not m:
        raise ValueError(f"not a duration: {text!r} (use 30m, 2h or minutes)")
    n, unit = float(m.group(1)), m.group(2) or "m"
    return n * {"s": 1, "m": 60, "h": 3600}[unit]
