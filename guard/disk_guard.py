#!/usr/bin/env python3
"""Machine guard: disk, SanDisk and memory. Notify-only: cleanup runs only for tiers in config.json "approved_tiers",
and processes are only stopped for kinds in "approved_stop_kinds". The memory commands (can-start, heavy, orphans,
sessions, mem, stop, hook) are in guard.py.

  disk_guard.py check [--no-notify]   measure, write the state file, notify if needed (launchd runs this every 2 min)
  disk_guard.py tick                  the 20-second refresh: disk, swap, pressure, SanDisk, queue and waits measured
                                      now, the process picture kept from the last check (launchd job ...disk-guard-tick)
  disk_guard.py line [--cached]       print the state line; --cached reuses one under 30 s old (no notify, no cleanup)
  disk_guard.py tiers [--paths]       what each cleanup tier would delete today (dry run, deletes nothing)
  disk_guard.py clean <tier>... [--run]   dry run; --run only works for approved tiers
  disk_guard.py test-notify           send one test notification
  disk_guard.py install | uninstall   load or remove the launchd job

The app's window onto the guard (26 Nov 2026; `--json` prints one JSON document, errors are {"error": ...} and a non-zero exit):
  disk_guard.py catalog [--json] [ID...]            scan the one cleanup list (catalog.py): what would go now, and why not
  disk_guard.py manual-clean [--json] [--dry-run] ID...   the app's button: one run, no approval needed, agents never call it
  disk_guard.py veto [--json]                       paths on stdin that a clean must not touch, with why
  disk_guard.py config [--json]                     the effective config, the tiers and stop kinds, what is editable
  disk_guard.py config-set KEY JSON_VALUE           validate and write one key of config.json (prints `config --json`)
  disk_guard.py queue-prune [--tmp-only]            the render queue's two cleanups (render_queue.sh calls this)

State (one call for agents):  cat ~/.local/state/disk-guard/status
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import growth  # noqa: E402
import machine  # noqa: E402

STATE = Path(os.environ.get("DISK_GUARD_STATE", Path.home() / ".local/state/disk-guard"))
CONFIG = Path(os.environ.get("DISK_GUARD_CONFIG", HERE / "config.json"))
QUEUE = Path(os.environ.get("RENDER_QUEUE_DIR", "/tmp/render-queue"))
PAUSE_PREFIX = "disk-guard|sandisk-eject"
LABEL = "com.rik.disk-guard"
LABELS = (LABEL, "com.rik.disk-guard-tick")
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
LOG = Path(os.environ.get("DISK_GUARD_LOG") or Path.home() / "Library/Logs/disk-guard.log")
GB = 1024 ** 3
DEFAULTS = {"threshold_gb": 25, "critical_gb": 8, "renotify_hours": 3, "sandisk": "/Volumes/SandiskSSD-Media",
            "approved_tiers": [], "clean_every_min": 30,
            # memory (26 Nov 2026)
            "swap_limit_gb": 12, "pressure_limit": 2, "heavy_min_free_gb": 8, "swap_jump_gb": 2, "disk_drop_gb": 5,
            "jump_window_min": 10, "session_warn_over": 6, "session_idle_min": 30, "idle_hours": 2,
            "ended_quiet_min": 30, "quiet_cpu_pct": 1.0, "protected_ports": {}, "approved_stop_kinds": [],
            # 27 Nov 2026: a warn band before each refusal, swap that refuses only with pressure, the one override,
            # waits that report. These defaults keep the old behaviour; config.json sets the calibrated values.
            "swap_warn_gb": 8, "swap_hard_gb": 64, "swap_needs_pressure": False, "heavy_warn_free_gb": 8,
            "override_floor_gb": 3, "override_max_min": 240, "wait_notify_min": 5, "wait_renotify_min": 30,
            "swap_hold_s": 0, "media_work_after_days": 3, "render_after_hours": 24, "desk_live_days": 7,
            "battery_warn_pct": 30, "battery_notify_min": 15, "idle_slot_notify_min": 3,
            # 3 Dec 2026: when disk falls fast, name the largest recently changed file (growth.py; reads only)
            "growth_roots": ["~/Documents", "~/Downloads"], "growth_min_mb": 500, "growth_budget_s": 15,
            "growth_keep_min": 30}
HISTORY_MAX_BYTES = 2_600_000        # about 14 days of 2-minute samples (27 Nov 2026: enough to recalibrate the limits)


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def log_file(msg: str) -> None:
    """A line in the log file without printing it: a --json command owns stdout."""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


def config() -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG.read_text()))
    except FileNotFoundError:
        pass
    return cfg


def alive(pid: str) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (ValueError, ProcessLookupError, OSError):
        return False


def queue_state() -> dict:
    """Live tickets of clip-desk/render_queue.sh. Read only: dead tickets are skipped, never removed."""
    run, wait, paused = [], [], False
    for t in sorted(QUEUE.glob("[!.]*")) if QUEUE.is_dir() else []:
        if not t.is_file():
            continue
        try:
            kv = dict(l.split("=", 1) for l in t.read_text(errors="replace").splitlines() if "=" in l)
        except OSError:
            continue
        if not alive(kv.get("pid", "")):
            continue
        label = kv.get("label", "?")
        if label.startswith(PAUSE_PREFIX):
            paused = True
            continue
        (run if kv.get("state") == "running" else wait).append(label)
    return {"running": run, "waiting": wait, "paused": paused, "active": bool(run or wait)}


def mounted_path(path: str) -> str | None:
    """Where the drive is mounted now, or None. macOS mounts it at "<name> 1" when the old mount point folder was left
    behind (after an unclean unplug), so the configured path alone can read MISSING while the drive is in.
    DISK_GUARD_FAKE_SANDISK (a folder) is for tests."""
    fake = os.environ.get("DISK_GUARD_FAKE_SANDISK")
    if fake is not None:
        return fake if fake and os.path.isdir(fake) else None
    if os.path.ismount(path):
        return path
    base = Path(path)
    try:
        for alt in sorted(base.parent.glob(base.name + " *")):
            if os.path.ismount(alt):
                return str(alt)
    except OSError:
        pass
    return None


# ---------------------------------------------------------------- the one override (27 Nov 2026)
def override_file() -> Path:
    return STATE / "override.json"


def override_state() -> dict | None:
    """The live override, or None. While it holds, the guard's refusals become warnings, except the disk floor."""
    doc = read_json(override_file(), None)
    if not doc or doc.get("until", 0) <= time.time():
        return None
    doc["left_min"] = round((doc["until"] - time.time()) / 60)
    return doc


def set_override(minutes: float, why: str, by: str) -> dict:
    cfg = config()
    if not why.strip():
        raise ValueError("say why (Rik's words), for example --why \"Rik: go anyway for the EP41 renders\"")
    if not 1 <= minutes <= cfg["override_max_min"]:
        raise ValueError(f"minutes must be from 1 to {cfg['override_max_min']}")
    now = time.time()
    doc = {"set_at": int(now), "until": int(now + minutes * 60), "minutes": minutes, "why": why.strip(), "by": by}
    STATE.mkdir(parents=True, exist_ok=True)
    write_atomic(override_file(), json.dumps(doc))
    with (STATE / "overrides.jsonl").open("a") as fh:
        fh.write(json.dumps({"t": int(now), "event": "on", **doc}) + "\n")
    log_file(f"override ON for {minutes:g} min, until {datetime.fromtimestamp(doc['until']):%H:%M}, by {by}: {doc['why']}")
    return doc


def clear_override(by: str) -> bool:
    was = override_state()
    try:
        override_file().unlink()
    except OSError:
        pass
    if was:
        with (STATE / "overrides.jsonl").open("a") as fh:
            fh.write(json.dumps({"t": int(time.time()), "event": "off", "by": by}) + "\n")
        log_file(f"override OFF by {by} ({was['left_min']} min were left)")
    return was is not None


def swap_readings() -> list:
    return read_json(STATE / "swap_recent.json", [])


def remember_swap(swap: float) -> None:
    """The tick and the check keep 15 minutes of swap readings for the hold rule."""
    now = time.time()
    rows = [r for r in swap_readings() if now - r[0] <= 900] + [[round(now, 1), swap]]
    STATE.mkdir(parents=True, exist_ok=True)
    write_atomic(STATE / "swap_recent.json", json.dumps(rows))


def swap_held(cfg: dict, now_gb: float) -> float | None:
    """The lowest swap over the last swap_hold_s, or None when the rule is off or the readings do not cover the window
    (then the current value counts, as before)."""
    hold = cfg.get("swap_hold_s", 0)
    if not hold:
        return None
    now = time.time()
    rows = swap_readings()
    if not rows or now - rows[0][0] < hold or now - rows[-1][0] > 60:
        return None
    return min([r[1] for r in rows if now - r[0] <= hold] + [now_gb])


def measure(cfg: dict) -> dict:
    """Disk, SanDisk, render queue, swap and pressure. Fast (under 0.2 s); full() adds the process picture."""
    fake = os.environ.get("DISK_GUARD_FAKE_FREE_GB")
    free = float(fake) if fake else shutil.disk_usage("/").free / GB
    ssd = mounted_path(cfg["sandisk"])
    ssd_free = None
    if ssd:
        try:
            ssd_free = shutil.disk_usage(ssd).free / GB
        except OSError:
            pass
    mem = machine.settled(machine.quick(), cfg["pressure_limit"])
    held_gb = swap_held(cfg, mem["swap_used_gb"])
    if held_gb is not None:
        mem["swap_held_gb"] = held_gb
    held = machine.blockers(mem, free, cfg)
    q = queue_state()
    try:
        pw = machine.power()
    except Exception:
        pw = {"source": "unknown", "pct": None, "state": "", "remaining": ""}
    warns = machine.warnings(mem, free, cfg) + machine.power_warnings(pw, q["active"], cfg)
    ov = override_state()
    blockers = held
    if ov:
        warns = [f"let through by the override: {b}" for b in held] + warns
        blockers = ([f"{free:.1f} GB disk free (floor {cfg['override_floor_gb']}, holds even with the override)"]
                    if free < cfg["override_floor_gb"] else [])
    return {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "t": round(time.time(), 1),
            "free_gb": round(free, 1),
            "threshold_gb": cfg["threshold_gb"], "low": free < cfg["threshold_gb"], "swap_used_gb": mem["swap_used_gb"],
            "mem": mem, "blockers": blockers, "held_by_guard": held, "warnings": warns, "override": ov,
            "swap_limit_gb": cfg["swap_limit_gb"],
            "sandisk_mounted": ssd is not None, "sandisk_path": ssd,
            "sandisk_free_gb": None if ssd_free is None else round(ssd_free, 1),
            "queue": q, "power": pw, "approved_tiers": cfg["approved_tiers"]}


def read_json(p: Path, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def full(cfg: dict, m: dict, keep_samples: bool = False) -> dict:
    """Adds groups, sessions and background processes. Only `check` saves the quiet-time samples. If this half breaks,
    the disk half still works."""
    try:
        snap, samples = machine.snapshot(cfg, read_json(STATE / "quiet.json", {}))
    except Exception as err:
        log(f"memory snapshot failed: {type(err).__name__}: {err}")
        return m
    snap.update(m["mem"])
    spare = {c["pid"] for c in machine.unused(snap["background"])}
    for c in snap["background"]:                     # what the app shows beside each Stop button
        c["verdict"] = machine.verdict(c, spare)
        c["can_stop"] = not c["protected"] and not c["connected"]
    m["stop_first"] = machine.stop_first(snap)
    m["mem"] = snap
    m["procs_t"] = round(time.time(), 1)
    m["free_it"] = machine.free_it(snap, m["free_gb"], cfg) if m["held_by_guard"] else ""
    if keep_samples:
        STATE.mkdir(parents=True, exist_ok=True)
        write_atomic(STATE / "quiet.json", json.dumps(samples))
    return m


def memory_text(m: dict) -> str:
    mem = m["mem"]
    head = f"heavy jobs REFUSED: {', '.join(m['blockers'])}" if m["blockers"] else "heavy jobs OK"
    if m.get("override") and not m["blockers"]:
        ov = m["override"]
        head = (f"heavy jobs LET THROUGH by the override until {datetime.fromtimestamp(ov['until']):%H:%M} "
                f"({ov['why'][:60]})")
    elif m.get("warnings"):
        head += f", WARN: {', '.join(m['warnings'])}"
    if m["blockers"] and m.get("free_it"):
        head += f" (frees it: {m['free_it']})"
    out = f"{head} | swap {mem['swap_used_gb']} GB (limit {m['swap_limit_gb']}), pressure {mem['pressure_name']}"
    if "groups" in mem:
        g = {k: v["mem_gb"] for k, v in mem["groups"].items()}
        idle = sum(1 for s in mem["sessions"] if s["idle"])
        spare = machine.unused(mem["background"])
        out += (f" | GB: Claude sessions {g['claude']} ({len(mem['sessions'])} live, {idle} idle), Claude app "
                f"{g['claude-app']}, web browsers {g['browser']}, dev/Studio servers {g['server']}, headless "
                f"{g['headless']}, renders and builds {g['render']} | unused background {len(spare)} "
                f"({sum(c['mem_gb'] for c in spare):.1f} GB)")
    return out


def status_line(m: dict) -> str:
    q = m["queue"]
    first = (q["running"] or q["waiting"] or [""])[0]
    qs = f"{len(q['running'])} running, {len(q['waiting'])} waiting ({first})" if q["active"] else "idle"
    if q["paused"]:
        qs += ", PAUSED by sandisk-eject"
    disk = (f"LOW free {m['free_gb']} GB (under {m['threshold_gb']})" if m["low"] else f"OK free {m['free_gb']} GB")
    ssd = "SanDisk MISSING"
    if m["sandisk_mounted"]:
        ssd = "SanDisk mounted" + (f" ({m['sandisk_free_gb']:.0f} GB free)" if m["sandisk_free_gb"] is not None else "")
    auto = ",".join(m["approved_tiers"]) or "off (notify only)"
    pw = m.get("power") or {}
    pstr = ""
    if pw.get("source") == "battery":
        pstr = f" | ON BATTERY {pw.get('pct')}%" + (f" ({pw['remaining']} left)" if pw.get("remaining") else "")
    elif pw.get("source") == "ac":
        pstr = " | power AC"
    w = m.get("waits") or []
    il = m.get("idle_slot")
    if il and il["min"] >= 1:
        qs += f", NOTHING RENDERING for {il['min']:.0f} min" + (f" ({il['reason'][:90]})" if il.get("reason") else "")
    if w:
        qs += (f", {len(w)} held by the guard, longest {w[0]['waited_min']:.0f} min ('{w[0]['label']}'); wake: "
               f"guard.py wait-for job '<label>'")
    stamp = f"as of {m['at'][11:19]}"
    if m.get("procs_t") and m.get("t") and m["t"] - m["procs_t"] > 90:
        stamp += f", processes as of {datetime.fromtimestamp(m['procs_t']):%H:%M}"
    if m.get("growth"):
        disk += f" | DISK FALLING, as of {m['growth']['at'][11:16]}: {growth.text(m['growth'])}"
    return (f"{m['at'][:10]} {stamp} | {disk} | {memory_text(m)} | {ssd}{pstr} | render queue {qs}"
            f" | auto-clean {auto}")


def write_atomic(p: Path, text: str) -> None:
    tmp = p.with_name(f".{p.name}.{os.getpid()}")
    tmp.write_text(text)
    tmp.replace(p)


def save(m: dict) -> str:
    STATE.mkdir(parents=True, exist_ok=True)
    line = status_line(m)
    write_atomic(STATE / "status", line + "\n")
    write_atomic(STATE / "status.json", json.dumps(m, indent=2) + "\n")
    return line


def notify(title: str, body: str) -> bool:
    if os.environ.get("DISK_GUARD_NO_NOTIFY"):
        log(f"notification suppressed (DISK_GUARD_NO_NOTIFY): {title}: {body}")
        return True
    r = subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e",
                        'display notification (item 2 of argv) with title (item 1 of argv) sound name "Funk"',
                        "-e", "end run", title, body], capture_output=True, text=True)
    log(f"notification rc {r.returncode}: {title}: {body}" + (f" ({r.stderr.strip()})" if r.returncode else ""))
    return r.returncode == 0


def due(sent: dict, key: str, active: bool, every_h: float, gap_h: float = 0.5) -> bool:
    """True when an alert should fire: newly true, or still true after the repeat interval. With a check every 2
    minutes a value can flap around its limit, so the same alert is never sent twice within gap_h."""
    was, sent[key + "_on"] = sent.get(key + "_on", False), active
    if not active:
        return False
    since = time.time() - sent.get(key, 0)
    return since >= every_h * 3600 or (not was and since >= gap_h * 3600)


def record(m: dict, cfg: dict) -> str | None:
    """Appends one sample to history.jsonl and says so when swap or disk moved fast within the window."""
    path, now, mem = STATE / "history.jsonl", time.time(), m["mem"]
    try:
        lines = path.read_text().splitlines()
    except OSError:
        lines = []
    recent = []
    for line in lines[-60:]:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if now - row["t"] <= cfg["jump_window_min"] * 60 + 30:
            recent.append(row)
    new = json.dumps({"t": int(now), "free_gb": m["free_gb"], "swap_gb": mem["swap_used_gb"],
                      "pressure": mem["pressure"], "queue_active": m["queue"]["active"],
                      "groups": {k: v["mem_gb"] for k, v in mem.get("groups", {}).items()}})
    STATE.mkdir(parents=True, exist_ok=True)
    if sum(len(line) for line in lines) > HISTORY_MAX_BYTES:          # trim rarely, append otherwise
        write_atomic(path, "\n".join(lines[len(lines) // 3:] + [new]) + "\n")
    else:
        with path.open("a") as fh:
            fh.write(new + "\n")
    if not recent:
        return None
    jump = mem["swap_used_gb"] - min(r["swap_gb"] for r in recent)
    drop = max(r["free_gb"] for r in recent) - m["free_gb"]
    if drop >= cfg["disk_drop_gb"]:
        m["disk_drop_gb"] = round(drop, 1)               # tells check() to look for the file (growth.py)
    if jump >= cfg["swap_jump_gb"]:
        return f"Swap grew {jump:.1f} GB in {cfg['jump_window_min']} min, now {mem['swap_used_gb']} GB."
    if drop >= cfg["disk_drop_gb"]:
        return f"Disk lost {drop:.1f} GB in {cfg['jump_window_min']} min, {m['free_gb']} GB left."
    return None


def alerts(m: dict, cfg: dict, climb: str | None = None) -> None:
    path = STATE / "notify.json"
    sent = read_json(path, {})
    every, q, mem = cfg["renotify_hours"], m["queue"], m["mem"]
    low = due(sent, "low", m["low"], every)
    critical = due(sent, "critical", m["free_gb"] < cfg["critical_gb"], every)
    if low or critical:
        body = f"{m['free_gb']} GB free (limit {m['threshold_gb']}). Swap uses {m['swap_used_gb']} GB."
        if q["active"]:
            body += " Renders are queued."
        if notify("Disk almost full" if critical else "Disk space low", body):
            sent["low"] = time.time()
            if critical:
                sent["critical"] = time.time()
    if due(sent, "sandisk", not m["sandisk_mounted"] and q["active"], every):
        job = (q["running"] or q["waiting"])[0]
        if notify("SanDisk is not mounted", f"The render queue is active ({job}). Plug in the SanDisk."):
            sent["sandisk"] = time.time()
    short = machine.memory_over(mem, cfg) and not m.get("override")
    if due(sent, "memory", short and not m.get("waits"), every) and "sessions" in mem:
        if notify("Memory is over the limit", f"{', '.join(m['blockers'])}. Frees it: {m.get('free_it') or machine.stop_first(mem)}"):
            sent["memory"] = time.time()
    wait_alerts(m, cfg)
    il = m.get("idle_slot")
    stuck = bool(il) and il["min"] >= cfg["idle_slot_notify_min"]
    if due(sent, "idle_slot", stuck, 0.5, gap_h=0.25):
        if notify(f"Nothing is rendering, {len(q['waiting'])} job(s) waiting",
                  f"For {il['min']:.0f} min. The queue says: {il.get('reason') or 'see render_queue.sh status'}."):
            sent["idle_slot"] = time.time()
    pw = m.get("power") or {}
    on_battery_busy = pw.get("source") == "battery" and q["active"]
    if due(sent, "battery", on_battery_busy, cfg["battery_notify_min"] / 60, gap_h=cfg["battery_notify_min"] / 60):
        job = (q["running"] or q["waiting"])[0]
        left = f", about {pw['remaining']} left" if pw.get("remaining") else ""
        if notify("Plug in: a render is on battery",
                  f"{pw.get('pct')}%{left} ({job}). Closing the lid or a flat battery sleeps the Mac and kills the render."):
            sent["battery"] = time.time()
    if due(sent, "climb", climb is not None, 1) and "groups" in mem:
        big = max((k for k in mem["groups"] if k != "other"), key=lambda k: mem["groups"][k]["mem_gb"])
        body = f"{climb} Largest group: {machine.GROUPS[big]}, {mem['groups'][big]['mem_gb']} GB."
        if m.get("growth") and m.get("disk_drop_gb"):
            body = f"{climb} Growing: {growth.text(m['growth'])}. Largest memory group: {machine.GROUPS[big]}, {mem['groups'][big]['mem_gb']} GB."
        if notify("Memory or disk is moving fast", body):
            sent["climb"] = time.time()
    live = mem.get("sessions", [])
    if due(sent, "sessions", len(live) > cfg["session_warn_over"], every):
        idle = [s["title"] for s in live if s["idle"]]
        tail = (f"Idle {cfg['session_idle_min']}+ min, archive if done: {machine.names(idle, 4)}." if idle
                else "None has been idle long enough to name.")
        if notify(f"{len(live)} Claude sessions are live", f"Over {cfg['session_warn_over']}. {tail}"):
            sent["sessions"] = time.time()
    write_atomic(path, json.dumps(sent))


def auto_clean(m: dict, cfg: dict, notify_on: bool) -> dict:
    """Runs only the approved tiers, only while free space is under the threshold, and at most every clean_every_min:
    the check runs every 2 minutes, but wiping the same caches that often would slow the work that fills them."""
    import tiers
    approved = [t for t in cfg["approved_tiers"] if t in tiers.TIERS]
    if not (m["low"] and approved):
        return m
    stamp = STATE / "last_clean"
    try:
        if time.time() - stamp.stat().st_mtime < cfg["clean_every_min"] * 60 - 30:
            return m
    except OSError:
        pass
    STATE.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    before = m["free_gb"]
    for t in approved:
        try:
            tiers.apply(t, log=log)
        except Exception as err:
            log(f"auto-clean {t} failed: {err}")
    after = measure(cfg)
    gained = after["free_gb"] - before
    if gained >= 0.5 and notify_on:
        notify("Disk guard cleaned up", f"Freed {gained:.1f} GB ({', '.join(approved)}). {after['free_gb']} GB free now.")
    return after


def wait_alerts(m: dict, cfg: dict) -> None:
    """One notification for the jobs the guard holds back: when the first passes wait_notify_min, then every
    wait_renotify_min. It says what waits, why, and the one thing that frees it."""
    import waits
    rows, now = m.get("waits") or [], time.time()
    due_rows = [w for w in rows if (not w.get("notified") and now - w["since"] >= cfg["wait_notify_min"] * 60)
                or (w.get("notified") and now - w["notified"] >= cfg["wait_renotify_min"] * 60)]
    if not due_rows:
        return
    first = rows[0]
    title = (f"Waiting {first['waited_min']:.0f} min: {first['label']}" if len(rows) == 1 else
             f"{len(rows)} jobs waiting, longest {first['waited_min']:.0f} min")
    body = f"Held by the guard: {', '.join(first['why'])}."
    if m.get("free_it"):
        body += f" Frees it: {m['free_it']}."
    body += " Or Disk Doctor: let heavy jobs through."
    if notify(title, body):
        for w in rows:
            waits.touch_notified(w)


def auto_stop(m: dict, cfg: dict) -> None:
    """Asks processes of approved kinds to quit, only while memory is over the limit. The list is empty until Rik says."""
    mem = m["mem"]
    over = machine.memory_over(mem, cfg)
    if not (over and "background" in mem):
        return
    for kind in cfg["approved_stop_kinds"]:
        if kind in machine.STOP_KINDS:
            try:
                machine.stop(mem["background"], kind, cfg, log=log)
            except Exception as err:
                log(f"auto-stop {kind} failed: {err}")


def log_if_news(m: dict, line: str) -> None:
    """The log gets a line when something changes, and every 30 minutes otherwise. The state file has every check."""
    mark = STATE / "last_logged.json"
    now, old = time.time(), read_json(mark, {})
    state = [m["low"], bool(m["blockers"]), m["sandisk_mounted"], m["queue"]["active"]]
    if state != old.get("state") or now - old.get("t", 0) >= 1800:
        log(line)
        write_atomic(mark, json.dumps({"t": now, "state": state}))


def idle_slot(m: dict) -> dict:
    """Nothing renders while jobs wait (27 Nov 2026: the heavy slot sat empty 9 min behind the queue's load rule and
    nobody knew). Keeps when that started in <state>/idle_slot.json; m["idle_slot"] = {since, min, reason} or None.
    The reason is the queue's own waiting line for its first job (render_queue.sh status, only while idle)."""
    q, path = m["queue"], STATE / "idle_slot.json"
    idle = bool(q["waiting"]) and not q["running"] and not q["paused"]
    prev = read_json(path, {})
    if not idle:
        if prev:
            path.unlink(missing_ok=True)
        m["idle_slot"] = None
        return m
    since = prev.get("since") or time.time()
    reason = prev.get("reason", "")
    if time.time() - prev.get("reason_t", 0) > 60:
        try:
            out = subprocess.run(["/bin/bash", str(Path.home() / "Documents/rik-code/projects/clip-desk/render_queue.sh"),
                                  "status"], capture_output=True, text=True, timeout=20).stdout
            line = next((l for l in out.splitlines() if l.strip().startswith("waiting")), "")
            reason = line[line.rfind("(") + 1:line.rfind(")")] if "(" in line else line.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        prev["reason_t"] = time.time()
    doc = {**prev, "since": since, "reason": reason, "waiting": len(q["waiting"])}
    STATE.mkdir(parents=True, exist_ok=True)
    write_atomic(path, json.dumps(doc))
    m["idle_slot"] = {"since": since, "min": round((time.time() - since) / 60, 1), "reason": reason}
    return m


def with_waits(m: dict) -> dict:
    """Adds the jobs held by the guard and the live wait-for processes (both sweep dead entries)."""
    try:
        import waits
        m["waits"], m["waiters"] = waits.sweep(), waits.waiters()
    except Exception as err:
        log(f"wait sweep failed: {type(err).__name__}: {err}")
    try:
        idle_slot(m)
    except Exception as err:
        log(f"idle slot check failed: {type(err).__name__}: {err}")
    return m


def cmd_tick(_a) -> int:
    """Every 20 s (launchd): what can change fast is measured now (under 0.2 s), the process picture (2 to 5 s) is kept
    from the last check and stamped with its own time. No notifications, no cleanup."""
    cfg = config()
    m = measure(cfg)
    remember_swap(m["swap_used_gb"])
    prev = read_json(STATE / "status.json", {})
    pm = prev.get("mem") or {}
    if "groups" in pm and time.time() - prev.get("procs_t", 0) < 600:
        m["mem"] = {**pm, **m["mem"]}
        m["procs_t"] = prev["procs_t"]
        m["stop_first"] = prev.get("stop_first", "")
        m["free_it"] = machine.free_it(m["mem"], m["free_gb"], cfg) if m["held_by_guard"] else ""
    g = growth.carry(prev.get("growth"), cfg)
    if g:
        m["growth"] = g
    with_waits(m)
    if read_json(STATE / "status.json", {}).get("procs_t", 0) > m.get("procs_t", 0) + 1:
        return 0                         # a check wrote a newer picture meanwhile: keep it, the next tick merges it
    save(m)
    return 0


def cmd_check(a) -> int:
    cfg = config()
    m = with_waits(full(cfg, measure(cfg), keep_samples=True))
    remember_swap(m["swap_used_gb"])
    climb = record(m, cfg)
    prev_growth = read_json(STATE / "status.json", {}).get("growth")
    m["growth"] = None
    if m.get("disk_drop_gb"):
        try:
            m["growth"] = growth.scan(cfg, m["mem"].get("sessions"), prev_growth)
            log(f"disk drop {m['disk_drop_gb']} GB: {growth.text(m['growth'])} (scan {m['growth']['took_s']} s)")
        except Exception as err:
            log(f"growth scan failed: {type(err).__name__}: {err}")
    if m["growth"] is None:
        m["growth"] = growth.carry(prev_growth, cfg)
    line = save(m)                       # state and alerts first: a cleanup can take minutes on a busy machine
    if not a.no_notify:
        alerts(m, cfg, climb)
    log_if_news(m, line)
    auto_stop(m, cfg)
    if cfg["approved_tiers"] and m["low"]:
        after = auto_clean(m, cfg, not a.no_notify)
        if after is not m:               # cleanup ran: show the new free space without listing processes again
            after["mem"] = {**m["mem"], **after["mem"]}
            for k in ("stop_first", "procs_t", "free_it", "waits", "waiters", "growth", "disk_drop_gb"):
                if k in m:
                    after[k] = m[k]
            log_if_news(after, save(after))
    return 0


def cmd_line(a) -> int:
    if a.cached:
        try:
            if time.time() - (STATE / "status").stat().st_mtime < 30:
                print((STATE / "status").read_text().strip())
                return 0
        except OSError:
            pass
    cfg = config()
    m = with_waits(full(cfg, measure(cfg)))
    m["growth"] = growth.carry(read_json(STATE / "status.json", {}).get("growth"), cfg)
    print(save(m))
    return 0


def gb(n: int) -> str:
    return f"{n / GB:.2f} GB"


def show(tier: str, with_paths: bool) -> int:
    import tiers
    title, cost, _fn = tiers.TIERS[tier]
    rows = tiers.plan(tier)
    total = sum(e["bytes"] for e in rows)
    ok = "approved" if tier in config()["approved_tiers"] else "not approved"
    print(f"\n[{tier}] {title}: {gb(total)} ({ok})\n  {cost}")
    for e in rows:
        if e["skip"]:
            print(f"  skipped   {e['label']}: {e['skip']}")
            continue
        if not e["bytes"] and not e["measured"]:
            print(f"  -         {e['label']}: nothing")
            continue
        how = f"runs: {' '.join(e['cmd'])}" if e["cmd"] else ""
        print(f"  {gb(e['bytes']):>9} {e['label']}  {how}" + (f"  ({e['note']})" if e["note"] else ""))
        if with_paths:
            for p in e["measured"]:
                print(f"              {p.replace(str(Path.home()), '~')}")
    return total


POLICY_TIERS = ("old-renders", "media-work", "packages", "xcode")


def cmd_policy(a) -> int:
    """The storage policy's dry run for Disk Doctor: per tier what would go now, what is held and why. Deletes nothing."""
    import tiers
    cfg, out = config(), []
    for t in POLICY_TIERS:
        rows = tiers.plan(t)
        out.append({"id": t, "title": tiers.TIERS[t][0], "cost": tiers.TIERS[t][1], "approved": t in cfg["approved_tiers"],
                    "bytes": sum(e["bytes"] for e in rows), "held_bytes": sum(e.get("held_bytes", 0) for e in rows),
                    "entries": [{"label": e["label"], "bytes": e["bytes"], "held_bytes": e.get("held_bytes", 0),
                                 "skip": e["skip"], "paths": [p.replace(str(Path.home()), "~") for p in e["measured"]][:50]}
                                for e in rows]})
    emit({"at": datetime.now().astimezone().isoformat(timespec="seconds"), "free_gb": measure(cfg)["free_gb"],
          "threshold_gb": cfg["threshold_gb"], "tiers": out})
    return 0


def cmd_tiers(a) -> int:
    import tiers
    total = sum(show(t, a.paths) for t in tiers.TIERS)
    print(f"\nAll tiers together: {gb(total)}. Dry run, nothing deleted.")
    return 0


def cmd_clean(a) -> int:
    import tiers
    bad = [t for t in a.tier if t not in tiers.TIERS]
    if bad:
        print(f"unknown tier(s): {', '.join(bad)}. Known: {', '.join(tiers.TIERS)}", file=sys.stderr)
        return 2
    if not a.run:
        for t in a.tier:
            show(t, True)
        print("\nDry run, nothing deleted.")
        return 0
    blocked = [t for t in a.tier if t not in config()["approved_tiers"]]
    if blocked:
        print(f"refused: {', '.join(blocked)} not in approved_tiers of {CONFIG}. Only Rik's yes adds a tier.",
              file=sys.stderr)
        return 3
    before = shutil.disk_usage("/").free
    for t in a.tier:
        tiers.apply(t, log=log)
    print(f"free: {gb(before)} -> {gb(shutil.disk_usage('/').free)}")
    return 0


def cmd_test(_a) -> int:
    m = measure(config())
    return 0 if notify("Disk guard test", f"Test only. {m['free_gb']} GB free, SanDisk "
                                          f"{'mounted' if m['sandisk_mounted'] else 'missing'}.") else 1


def cmd_install(_a) -> int:
    """Loads both launchd jobs: the 2-minute check and the 20-second tick (27 Nov 2026)."""
    dom, rc = f"gui/{os.getuid()}", 0
    for label in LABELS:
        tpl = plistlib.loads((HERE / f"{label}.plist").read_bytes())
        dest = PLIST.parent / f"{label}.plist"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(plistlib.dumps(tpl))
        subprocess.run(["launchctl", "bootout", f"{dom}/{label}"], capture_output=True)
        r = subprocess.run(["launchctl", "bootstrap", dom, str(dest)], capture_output=True, text=True)
        print(f"installed {dest} (rc {r.returncode}) {r.stderr.strip()}")
        rc = rc or r.returncode
    return rc


def cmd_uninstall(_a) -> int:
    for label in LABELS:
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
        (PLIST.parent / f"{label}.plist").unlink(missing_ok=True)
    print("removed the launchd jobs")
    return 0


# ---------------------------------------------------------------- the app's window onto the guard (26 Nov 2026)
NUMBERS = {"swap_limit_gb": ("number", 1, 64), "threshold_gb": ("number", 5, 400), "critical_gb": ("number", 1, 100),
           "heavy_min_free_gb": ("number", 0, 100), "session_warn_over": ("integer", 1, 50),
           "swap_warn_gb": ("number", 1, 64), "swap_hard_gb": ("number", 1, 64), "heavy_warn_free_gb": ("number", 0, 100),
           "override_floor_gb": ("number", 0, 50), "wait_notify_min": ("integer", 1, 240),
           "swap_hold_s": ("integer", 0, 900), "battery_warn_pct": ("integer", 0, 100)}


def editable() -> dict:
    """What config-set accepts, in the shape the app reads: {key: {type, min, max, choices}}."""
    import tiers
    out = {k: {"type": t, "min": lo, "max": hi, "choices": None} for k, (t, lo, hi) in NUMBERS.items()}
    out["pressure_limit"] = {"type": "choice", "min": None, "max": None, "choices": [2, 4]}
    out["swap_needs_pressure"] = {"type": "bool", "min": None, "max": None, "choices": [True, False]}
    out["approved_tiers"] = {"type": "subset", "min": None, "max": None, "choices": list(tiers.TIERS)}
    out["approved_stop_kinds"] = {"type": "subset", "min": None, "max": None, "choices": list(machine.STOP_KINDS)}
    return out


def config_doc() -> dict:
    import tiers
    return {"config": config(), "tiers": [{"id": k, "title": v[0], "cost": v[1]} for k, v in tiers.TIERS.items()],
            "stop_kinds": [{"id": k, "description": v} for k, v in machine.STOP_KINDS.items()], "editable": editable()}


def validated(key: str, value):
    spec = editable().get(key)
    if spec is None:
        raise ValueError(f"'{key}' is not editable. Editable: {', '.join(editable())}")
    kind = spec["type"]
    if kind in ("number", "integer"):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        if kind == "integer":
            ok = isinstance(value, int) and not isinstance(value, bool)
        if not ok or not spec["min"] <= value <= spec["max"]:
            raise ValueError(f"{key} must be {'a whole number' if kind == 'integer' else 'a number'} from {spec['min']} "
                             f"to {spec['max']}")
        return value
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        return value
    if kind == "choice":
        if isinstance(value, bool) or value not in spec["choices"]:
            raise ValueError(f"{key} must be one of {spec['choices']}")
        return value
    if not isinstance(value, list) or not all(isinstance(v, str) and v in spec["choices"] for v in value):
        raise ValueError(f"{key} must be a list holding only: {', '.join(spec['choices'])}")
    return list(dict.fromkeys(value))


def emit(doc: dict) -> None:
    print(json.dumps(doc))


def jsoncmd(fn):
    """--json commands print one document; any failure is {"error": ...} with exit 1 (exit 2 for a bad argument)."""
    def wrapped(a):
        try:
            return fn(a)
        except ValueError as err:
            emit({"error": str(err)})
            return 2
        except Exception as err:
            emit({"error": f"{type(err).__name__}: {err}"})
            return 1
    return wrapped


@jsoncmd
def cmd_catalog(a) -> int:
    import catalog
    try:
        rows = catalog.scan(a.ids or None, config()["approved_tiers"])
    except KeyError as err:
        raise ValueError(err.args[0])
    out = [catalog.public(r) for r in rows]
    if a.json:
        emit({"at": datetime.now().astimezone().isoformat(timespec="seconds"), "categories": out})
        return 0
    for c in out:
        note = f"  HELD: {c['blocked']}" if c["blocked"] else ""
        print(f"{gb(c['size_bytes']):>10}  risk {c['risk']}  {c['id']:<26} {c['method']:<7} "
              f"{'one-click' if c['one_click'] else ''}{note}")
    print(f"\n{gb(sum(c['size_bytes'] for c in out))} in {len(out)} categories. Nothing was deleted.")
    return 0


@jsoncmd
def cmd_manual_clean(a) -> int:
    """Rik's button. One run; it never adds a tier to approved_tiers. Only a real run is written to manual.jsonl."""
    import catalog
    res = catalog.manual_clean(a.ids, a.dry_run, config()["approved_tiers"])
    if not a.dry_run:
        STATE.mkdir(parents=True, exist_ok=True)
        rec = {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "ids": a.ids,
               "recovered_bytes": res["recovered_bytes"],
               "per_category": [{k: r[k] for k in ("id", "recovered_bytes", "trashed_bytes", "error")}
                                for r in res["per_category"]]}
        with (STATE / "manual.jsonl").open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
        bad = [f"{r['id']}: {r['error']}" for r in res["per_category"] if r["error"]]
        log_file(f"manual clean (the app's button) {', '.join(a.ids)}: recovered {gb(res['recovered_bytes'])}"
                 + (f"; held or failed: {'; '.join(bad)}" if bad else ""))
    if a.json:
        emit(res)
        return 0
    for r in res["per_category"]:
        print(f"{gb(r['recovered_bytes']):>10}  {r['id']}" + (f"  ({r['error']})" if r["error"] else ""))
    print(f"\n{'Would recover' if a.dry_run else 'Recovered'} {gb(res['recovered_bytes'])}.")
    return 0


@jsoncmd
def cmd_veto(a) -> int:
    import catalog
    paths = [l.rstrip("\n") for l in sys.stdin if l.strip()]
    hit = catalog.veto(paths)
    if a.json:
        emit({"vetoed": hit})
    else:
        for v in hit:
            print(f"{v['path']}: {v['why']}")
        print(f"{len(hit)} of {len(paths)} vetoed.")
    return 0


@jsoncmd
def cmd_config(a) -> int:
    doc = config_doc()
    if a.json:
        emit(doc)
    else:
        for k, v in doc["config"].items():
            print(f"{k} = {json.dumps(v)}" + ("   (editable)" if k in doc["editable"] else ""))
    return 0


@jsoncmd
def cmd_config_set(a) -> int:
    try:
        value = json.loads(a.value)
    except ValueError:
        raise ValueError(f"{a.value!r} is not JSON (strings need quotes, lists need brackets)")
    value = validated(a.key, value)
    try:
        data = json.loads(CONFIG.read_text())
    except FileNotFoundError:
        data = {}
    except ValueError:
        raise RuntimeError(f"{CONFIG} is not valid JSON, left untouched")
    old = data.get(a.key, config()[a.key])
    data[a.key] = value
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(CONFIG, json.dumps(data, indent=2) + "\n")
    log_file(f"config-set {a.key}: {json.dumps(old)} -> {json.dumps(value)}")
    emit(config_doc())
    return 0


def cmd_queue_prune(a) -> int:
    import queue_prune
    return queue_prune.run(tmp_only=a.tmp_only)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--no-notify", action="store_true")
    c.set_defaults(fn=cmd_check)
    sub.add_parser("tick").set_defaults(fn=cmd_tick)
    ln = sub.add_parser("line")
    ln.add_argument("--cached", action="store_true")
    ln.set_defaults(fn=cmd_line)
    t = sub.add_parser("tiers")
    t.add_argument("--paths", action="store_true")
    t.set_defaults(fn=cmd_tiers)
    k = sub.add_parser("clean")
    k.add_argument("tier", nargs="+")
    k.add_argument("--run", action="store_true")
    k.set_defaults(fn=cmd_clean)
    cg = sub.add_parser("catalog")
    cg.add_argument("--json", action="store_true")
    cg.add_argument("ids", nargs="*")
    cg.set_defaults(fn=cmd_catalog)
    mc = sub.add_parser("manual-clean")
    mc.add_argument("--json", action="store_true")
    mc.add_argument("--dry-run", action="store_true")
    mc.add_argument("ids", nargs="+")
    mc.set_defaults(fn=cmd_manual_clean)
    vt = sub.add_parser("veto")
    vt.add_argument("--json", action="store_true")
    vt.set_defaults(fn=cmd_veto)
    cf = sub.add_parser("config")
    cf.add_argument("--json", action="store_true")
    cf.set_defaults(fn=cmd_config)
    po = sub.add_parser("policy")
    po.add_argument("--json", action="store_true")
    po.set_defaults(fn=jsoncmd(cmd_policy))
    cs = sub.add_parser("config-set")
    cs.add_argument("key")
    cs.add_argument("value")
    cs.set_defaults(fn=cmd_config_set)
    qp = sub.add_parser("queue-prune")
    qp.add_argument("--tmp-only", action="store_true")
    qp.set_defaults(fn=cmd_queue_prune)
    sub.add_parser("test-notify").set_defaults(fn=cmd_test)
    sub.add_parser("install").set_defaults(fn=cmd_install)
    sub.add_parser("uninstall").set_defaults(fn=cmd_uninstall)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
