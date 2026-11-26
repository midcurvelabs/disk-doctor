#!/usr/bin/env python3
"""Machine guard: disk, SanDisk and memory. Notify-only: cleanup runs only for tiers in config.json "approved_tiers",
and processes are only stopped for kinds in "approved_stop_kinds". The memory commands (can-start, heavy, orphans,
sessions, mem, stop, hook) are in guard.py.

  disk_guard.py check [--no-notify]   measure, write the state file, notify if needed (launchd runs this every 2 min)
  disk_guard.py line [--cached]       print the state line; --cached reuses one under 5 min old (no notify, no cleanup)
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

import machine  # noqa: E402

STATE = Path(os.environ.get("DISK_GUARD_STATE", Path.home() / ".local/state/disk-guard"))
CONFIG = Path(os.environ.get("DISK_GUARD_CONFIG", HERE / "config.json"))
QUEUE = Path(os.environ.get("RENDER_QUEUE_DIR", "/tmp/render-queue"))
PAUSE_PREFIX = "disk-guard|sandisk-eject"
LABEL = "com.rik.disk-guard"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
LOG = Path(os.environ.get("DISK_GUARD_LOG") or Path.home() / "Library/Logs/disk-guard.log")
GB = 1024 ** 3
DEFAULTS = {"threshold_gb": 25, "critical_gb": 8, "renotify_hours": 3, "sandisk": "/Volumes/SandiskSSD-Media",
            "approved_tiers": [], "clean_every_min": 30,
            # memory (26 Nov 2026)
            "swap_limit_gb": 12, "pressure_limit": 2, "heavy_min_free_gb": 8, "swap_jump_gb": 2, "disk_drop_gb": 5,
            "jump_window_min": 10, "session_warn_over": 6, "session_idle_min": 30, "idle_hours": 2,
            "ended_quiet_min": 30, "quiet_cpu_pct": 1.0, "protected_ports": {}, "approved_stop_kinds": []}
HISTORY_MAX_BYTES = 900_000          # about 3 days of 2-minute samples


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


def measure(cfg: dict) -> dict:
    """Disk, SanDisk, render queue, swap and pressure. Fast (under 0.2 s); full() adds the process picture."""
    fake = os.environ.get("DISK_GUARD_FAKE_FREE_GB")
    free = float(fake) if fake else shutil.disk_usage("/").free / GB
    ssd = cfg["sandisk"]
    mounted = os.path.ismount(ssd)
    ssd_free = None
    if mounted:
        try:
            ssd_free = shutil.disk_usage(ssd).free / GB
        except OSError:
            pass
    mem = machine.settled(machine.quick(), cfg["pressure_limit"])
    return {"at": datetime.now().astimezone().isoformat(timespec="seconds"), "free_gb": round(free, 1),
            "threshold_gb": cfg["threshold_gb"], "low": free < cfg["threshold_gb"], "swap_used_gb": mem["swap_used_gb"],
            "mem": mem, "blockers": machine.blockers(mem, free, cfg), "swap_limit_gb": cfg["swap_limit_gb"],
            "sandisk_mounted": mounted, "sandisk_free_gb": None if ssd_free is None else round(ssd_free, 1),
            "queue": queue_state(), "approved_tiers": cfg["approved_tiers"]}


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
    if keep_samples:
        STATE.mkdir(parents=True, exist_ok=True)
        write_atomic(STATE / "quiet.json", json.dumps(samples))
    return m


def memory_text(m: dict) -> str:
    mem = m["mem"]
    head = f"heavy jobs REFUSED: {', '.join(m['blockers'])}" if m["blockers"] else "heavy jobs OK"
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
    return (f"{m['at'][:16].replace('T', ' ')} | {disk} | {memory_text(m)} | {ssd} | render queue {qs}"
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
    short = mem["swap_used_gb"] >= cfg["swap_limit_gb"] or mem["pressure"] >= cfg["pressure_limit"]
    if due(sent, "memory", short, every) and "sessions" in mem:
        if notify("Memory is over the limit", f"{', '.join(m['blockers'])}. Stop first: {machine.stop_first(mem)}"):
            sent["memory"] = time.time()
    if due(sent, "climb", climb is not None, 1) and "groups" in mem:
        big = max((k for k in mem["groups"] if k != "other"), key=lambda k: mem["groups"][k]["mem_gb"])
        if notify("Memory or disk is moving fast",
                  f"{climb} Largest group: {machine.GROUPS[big]}, {mem['groups'][big]['mem_gb']} GB."):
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


def auto_stop(m: dict, cfg: dict) -> None:
    """Asks processes of approved kinds to quit, only while memory is over the limit. The list is empty until Rik says."""
    mem = m["mem"]
    over = mem["swap_used_gb"] >= cfg["swap_limit_gb"] or mem["pressure"] >= cfg["pressure_limit"]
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


def cmd_check(a) -> int:
    cfg = config()
    m = full(cfg, measure(cfg), keep_samples=True)
    climb = record(m, cfg)
    line = save(m)                       # state and alerts first: a cleanup can take minutes on a busy machine
    if not a.no_notify:
        alerts(m, cfg, climb)
    log_if_news(m, line)
    auto_stop(m, cfg)
    if cfg["approved_tiers"] and m["low"]:
        after = auto_clean(m, cfg, not a.no_notify)
        if after is not m:               # cleanup ran: show the new free space without listing processes again
            after["mem"] = {**m["mem"], **after["mem"]}
            if "stop_first" in m:
                after["stop_first"] = m["stop_first"]
            log_if_news(after, save(after))
    return 0


def cmd_line(a) -> int:
    if a.cached:
        try:
            if time.time() - (STATE / "status").stat().st_mtime < 300:
                print((STATE / "status").read_text().strip())
                return 0
        except OSError:
            pass
    cfg = config()
    print(save(full(cfg, measure(cfg))))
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
    tpl = plistlib.loads((HERE / f"{LABEL}.plist").read_bytes())
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_bytes(plistlib.dumps(tpl))
    dom = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{dom}/{LABEL}"], capture_output=True)
    r = subprocess.run(["launchctl", "bootstrap", dom, str(PLIST)], capture_output=True, text=True)
    print(f"installed {PLIST} (rc {r.returncode}) {r.stderr.strip()}")
    return r.returncode


def cmd_uninstall(_a) -> int:
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    PLIST.unlink(missing_ok=True)
    print("removed the launchd job")
    return 0


# ---------------------------------------------------------------- the app's window onto the guard (26 Nov 2026)
NUMBERS = {"swap_limit_gb": ("number", 1, 64), "threshold_gb": ("number", 5, 400), "critical_gb": ("number", 1, 100),
           "heavy_min_free_gb": ("number", 0, 100), "session_warn_over": ("integer", 1, 50)}


def editable() -> dict:
    """What config-set accepts, in the shape the app reads: {key: {type, min, max, choices}}."""
    import tiers
    out = {k: {"type": t, "min": lo, "max": hi, "choices": None} for k, (t, lo, hi) in NUMBERS.items()}
    out["pressure_limit"] = {"type": "choice", "min": None, "max": None, "choices": [2, 4]}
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
