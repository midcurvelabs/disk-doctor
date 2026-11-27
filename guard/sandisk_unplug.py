#!/usr/bin/env python3
"""sandisk_unplug.py: /unplug and /replug for the SanDisk (27 Nov 2026, Rik's ask).

  sandisk_unplug.py plan [--json]                 who uses the drive now: processes, render queue jobs, owner sessions
  sandisk_unplug.py unplug [--stop-renders] [--include-protected] [--dry-run] [--json]
                                                  write a manifest, stop what holds the drive, eject (via sandisk-eject)
  sandisk_unplug.py replug [--wait SECONDS] [--json]
                                                  drive back: resume the queue, reopen apps, print one message per
                                                  dependent session (the skill sends them)
  sandisk_unplug.py last [--json]                 the latest manifest

Rik typing /unplug is his yes to stop exactly the processes `plan` lists, nothing else. Two things still need his
explicit yes in the same turn, as flags: a running render on the drive (--stop-renders) and a protected Studio port
(--include-protected). Processes get SIGTERM only, never a force kill. macOS's own processes (Spotlight, Finder) are
left to diskutil. Manifests: ~/.local/state/disk-guard/unplug/, mode 600, command lines with tokens redacted.
"""
from __future__ import annotations

import argparse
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
import machine  # noqa: E402

HOME = Path.home()
VOL = os.environ.get("SANDISK_VOLUME", "/Volumes/SandiskSSD-Media")
LINKS = [str(HOME / "Documents/rik-media/GodModePod")]  # symlinks into the drive
QDIR = Path(os.environ.get("RENDER_QUEUE_DIR", "/tmp/render-queue"))
STATE = Path(os.environ.get("DISK_GUARD_STATE", str(HOME / ".local/state/disk-guard")))
OUT = STATE / "unplug"
EJECT = HERE / "sandisk-eject"
CONFIG = HERE / "config.json"
SYSTEM = {"mds", "mds_stores", "mdworker", "mdworker_shared", "fseventsd", "Finder", "QuickLookUIService", "kernel_task",
          "diskarbitrationd", "revisiond", "backupd", "mediaanalysisd", "photoanalysisd", "lsd", "deleted", "launchd",
          "spotlightknowledged", "corespotlightd", "fileproviderd", "bird", "cloudd", "nsurlsessiond"}
WAITER = {"tail", "grep", "sleep", "cat", "less", "head", "wc", "watch"}
SECRET = [re.compile(r"(Bearer\s+)\S+", re.I), re.compile(r"(Authorization:?\s+)\S+", re.I),
          re.compile(r"((?:token|secret|password|passwd|api[_-]?key|key)[=:]\s*)\S+", re.I),
          re.compile(r"(sk-[A-Za-z0-9_-]{4})[A-Za-z0-9_-]+"), re.compile(r"\b([0-9a-f]{8})[0-9a-f]{24,}\b")]


def redact(cmd: str) -> str:
    for r in SECRET:
        cmd = r.sub(lambda m: m.group(1) + "<redacted>", cmd)
    return cmd[:400]


def mounted() -> bool:
    return f" on {VOL} (" in machine.sh("/sbin/mount")


def ancestors(pid: int, procs: dict) -> set[int]:
    out, cur = set(), pid
    while cur in procs and cur > 1 and cur not in out:
        out.add(cur)
        cur = procs[cur]["ppid"]
    return out


def tree(pid: int, procs: dict) -> list[int]:
    kids: dict[int, list[int]] = {}
    for p in procs.values():
        kids.setdefault(p["ppid"], []).append(p["pid"])
    out, stack = [], [pid]
    while stack:
        cur = stack.pop()
        out.append(cur)
        stack.extend(kids.get(cur, []))
    return out


def open_files() -> dict[int, list[str]]:
    if not mounted():
        return {}
    files: dict[int, list[str]] = {}
    pid = 0
    for line in machine.sh("/usr/sbin/lsof", "-w", "-Fpn", "+f", "--", VOL, timeout=90).splitlines():
        if line[:1] == "p":
            pid = int(line[1:])
        elif line[:1] == "n" and pid:
            files.setdefault(pid, []).append(line[1:])
    return files


def tickets(procs: dict) -> list[dict]:
    out = []
    for t in sorted(QDIR.glob("[0-9]*")):
        try:
            kv = dict(l.split("=", 1) for l in t.read_text().splitlines() if "=" in l)
        except OSError:
            continue
        pid = int(kv.get("pid") or 0)
        if not pid or pid not in procs:
            continue
        label = kv.get("label", "")
        if label.startswith("disk-guard|"):
            continue
        state = "waiting" if kv.get("state") == "waiting" else "running"
        out.append({"ticket": t.name, "label": label, "pid": pid, "class": kv.get("class", "heavy"), "state": state})
    return out


SHELLS = {"zsh", "-zsh", "bash", "sh", "login", "disclaimer"}


def owner(pid: int, procs: dict, hint: str = "") -> dict:
    """The Claude session a process runs under: the claude process above it. A job started in a Terminal tab
    (run_in_terminal) has no session above it; then a live session whose title names the job's project is a guess."""
    for a in sorted(ancestors(pid, procs), key=lambda x: -len(ancestors(x, procs))):
        if machine.CLAUDE_SESSION.search(procs[a]["cmd"]) and "disclaimer" not in procs[a]["cmd"].split(" ", 1)[0]:
            sid = machine.host_session_id(a)
            if sid:
                meta = machine.session_meta(sid)
                return {"id": sid, "title": meta.get("title", "unknown session"),
                        "archived": meta.get("archived", False), "how": "process tree"}
    terminal = any("Claude Helper" in procs[a]["cmd"] for a in ancestors(pid, procs))
    out = {"id": None, "title": "Terminal tab" if terminal else None, "how": "terminal tab" if terminal else "none"}
    words = [w for w in re.split(r"[|/_\s-]+", hint) if re.fullmatch(r"(?i)(ep\d+|lf\d+|\d{2,3}|s\d+)", w)]
    if words:
        want = {w.lower() for w in words}
        best, score = None, 0
        for s in _live_sessions(procs):
            tw = {w.lower() for w in re.findall(r"(?i)\b(?:ep\d+|lf\d+|s\d+|\d{2,3})\b", s["title"] or "")}
            sc = len(want & tw) * 10 - len(tw - want)  # all named words, fewest extra (a segment thread is not the shorts one)
            if s["id"] and want & tw and sc > score:
                best, score = s, sc
        if best:
            return {"id": best["id"], "title": best["title"], "archived": False,
                    "how": f"guess: title names {', '.join(sorted(want))}"}
    return out


_LIVE: list[dict] | None = None


def _live_sessions(procs: dict) -> list[dict]:
    global _LIVE
    if _LIVE is None:
        _LIVE = machine.sessions(procs, 30)
    return _LIVE


def protected_ports() -> dict[str, str]:
    try:
        return json.loads(CONFIG.read_text()).get("protected_ports", {})
    except (OSError, ValueError):
        return {}


def plan() -> dict:
    procs = machine.processes()
    machine.classify(procs)
    me = ancestors(os.getpid(), procs)
    files = open_files()
    holders: dict[int, dict] = {}
    for pid, names in files.items():
        if pid in procs and pid not in me:
            holders[pid] = {"why": "open files", "files": sorted(set(names))[:6]}
    needles = [VOL] + LINKS
    for pid, p in procs.items():
        if pid in me or pid in holders or "sandisk_unplug" in p["cmd"] or "sandisk-eject" in p["cmd"]:
            continue
        if any(n in p["cmd"] for n in needles):
            holders[pid] = {"why": "command names the drive", "files": []}
    # keep only the top of each chain: a child of a holder dies with it
    tops = {pid for pid in holders if not (ancestors(procs[pid]["ppid"], procs) & set(holders))}
    listen, _conns = machine.ports()
    prot = protected_ports()
    queue = tickets(procs)
    qpids = {q["pid"]: q for q in queue}
    # the script that queued a render (and its log tee) is part of that render job
    for q in list(queue):
        par = procs.get(q["pid"], {}).get("ppid")
        if par in procs and os.path.basename(procs[par]["cmd"].split(" ", 1)[0]) not in SHELLS - {"bash"} \
                and not machine.CLAUDE_SESSION.search(procs[par]["cmd"]) and "Claude Helper" not in procs[par]["cmd"]:
            qpids.setdefault(par, q)
    rows = []
    for pid in sorted(tops):
        p = procs[pid]
        name = os.path.basename(p["cmd"].split(" ", 1)[0])
        app = re.search(r"/([^/]+)\.app/Contents/MacOS/", p["cmd"])
        tpids = tree(pid, procs)
        ports = sorted({port for t in tpids for port in listen.get(t, ())})
        ticket = next((qpids[a] for a in ancestors(pid, procs) if a in qpids), None)
        if name in SYSTEM:
            kind = "system"
        elif ticket or p["group"] == "render":
            kind = "render"
        elif p["group"] in ("server", "headless"):
            kind = "server"
        elif app and "Claude.app" not in p["cmd"]:
            kind = "app"
        elif name in WAITER or any(os.path.basename(procs[t]["cmd"].split(" ", 1)[0]) in WAITER for t in tpids[1:]):
            kind = "waiter"
        else:
            kind = "other"
        rows.append({"pid": pid, "kind": kind, "name": app.group(1) if app else name,
                     "app_path": p["cmd"].split("/Contents/MacOS/")[0] if app else None,
                     "cmd": redact(p["cmd"]), "cwd": machine.cwd_of(pid), "age_min": round(p["age_s"] / 60),
                     "ports": ports, "protected": [prot[str(x)] for x in ports if str(x) in prot],
                     "ticket": ticket["label"] if ticket else None,
                     "owner": owner(pid, procs, ticket["label"] if ticket else p["cmd"]), **holders[pid]})
    for q in queue:
        q["owner"] = owner(q["pid"], procs, q["label"])
        held = any(r["ticket"] == q["label"] for r in rows)
        q["needs_drive"] = held or q["label"].lower().startswith("gmp")
    sessions: dict[str, dict] = {}
    for r in rows:
        if r["kind"] != "system" and r["owner"]["id"]:
            s = sessions.setdefault(r["owner"]["id"], {**r["owner"], "processes": [], "queue": []})
            s["processes"].append(r["pid"])
    for q in queue:
        if q["needs_drive"] and q["owner"]["id"]:
            s = sessions.setdefault(q["owner"]["id"], {**q["owner"], "processes": [], "queue": []})
            s["queue"].append(q["label"])
    return {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "volume": VOL, "mounted": mounted(), "holders": rows,
            "queue": queue, "sessions": list(sessions.values())}


def show(pl: dict) -> None:
    print(f"SanDisk {pl['volume']}: {'mounted' if pl['mounted'] else 'NOT mounted'}")
    if not pl["holders"]:
        print("  nothing holds the drive")
    for r in pl["holders"]:
        o = r["owner"]
        who = (f"{o['title']} ({o['id']}, {o['how']})" if o["id"]
               else f"{o['title']}, no session found" if o["title"] else "no session (started outside Claude)")
        extra = f"  PROTECTED: {', '.join(r['protected'])}" if r["protected"] else ""
        print(f"  [{r['kind']}] {r['name']} pid {r['pid']}, {r['age_min']} min old, {r['why']}{extra}\n      owner: {who}")
        print(f"      cmd: {r['cmd'][:160]}")
    for q in pl["queue"]:
        flag = "needs the drive" if q["needs_drive"] else "does not need the drive"
        print(f"  queue {q['state']}: {q['label']} ({flag}), owner {q['owner']['title'] or 'none'}")
    print(f"  dependent sessions: {len(pl['sessions'])}")
    for s in pl["sessions"]:
        print(f"    {s['title']} ({s['id']})")


def save(man: dict) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    f = OUT / (man["id"] + ".json")
    f.write_text(json.dumps(man, indent=1))
    os.chmod(f, 0o600)
    (OUT / "latest").write_text(f.name)
    return f


def latest() -> dict | None:
    try:
        return json.loads((OUT / (OUT / "latest").read_text().strip()).read_text())
    except (OSError, ValueError):
        return None


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def stop(r: dict, procs: dict) -> str:
    if r["kind"] == "app":
        res = subprocess.run(["/usr/bin/osascript", "-e", f'tell application "{r["name"]}" to quit'],
                             capture_output=True, text=True, timeout=30)
        return "asked to quit" if res.returncode == 0 else f"quit refused: {res.stderr.strip()[:120]}"
    for pid in reversed(tree(r["pid"], procs)):  # children first
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    return "SIGTERM sent"


def unplug(a) -> int:
    pl = plan()
    if not pl["mounted"]:
        print(f"unplug: {VOL} is not mounted, nothing to do")
        return 0
    act = [r for r in pl["holders"] if r["kind"] != "system"]
    renders = [r for r in act if r["kind"] == "render"]
    running_drive = [q for q in pl["queue"] if q["state"] == "running" and q["needs_drive"]]
    prot = [r for r in act if r["protected"]]
    show(pl)
    if (renders or running_drive) and not a.stop_renders:
        names = ", ".join(sorted({r["ticket"] or r["name"] for r in renders} | {q["label"] for q in running_drive}))
        print(f"\nunplug: a render on the drive is running ({names}). Wait for it, or run again with --stop-renders "
              f"(Rik's yes). Nothing stopped.")
        return 3
    if prot and not a.include_protected:
        print(f"\nunplug: a protected Studio holds the drive ({', '.join(p for r in prot for p in r['protected'])}). "
              f"Run again with --include-protected only on Rik's yes. Nothing stopped.")
        return 4
    if a.dry_run:
        print(f"\nunplug: dry run. Would stop {len(act)} process(es), then eject.")
        return 0
    man = {"id": time.strftime("%Y%m%d-%H%M%S"), **pl, "status": "stopping", "stopped": [], "eject": None}
    f = save(man)
    procs = machine.processes()
    # a running render on the drive: stop its queue job tree too
    for q in running_drive:
        if q["pid"] in procs and not any(r["ticket"] == q["label"] for r in act):
            act.append({"pid": q["pid"], "kind": "render", "name": q["label"], "app_path": None, "owner": q["owner"],
                        "cmd": q["label"], "ticket": q["label"], "protected": []})
    for r in act:
        man["stopped"].append({"pid": r["pid"], "kind": r["kind"], "name": r["name"], "result": stop(r, procs)})
    deadline = time.time() + 15
    while time.time() < deadline and any(alive(r["pid"]) for r in act):
        time.sleep(0.5)
    left = [r for r in act if alive(r["pid"])]
    if left:
        man["status"] = "stop failed"
        save(man)
        print("\nunplug: still running after SIGTERM (no force kill, nothing ejected): "
              + ", ".join(f"{r['name']} pid {r['pid']}" for r in left))
        return 1
    env = {**os.environ, "SANDISK_EJECT_SLOT_WAIT": os.environ.get("SANDISK_EJECT_SLOT_WAIT", "8")}
    res = subprocess.run(["bash", str(EJECT)], capture_output=True, text=True, env=env, timeout=600)
    man["eject"] = {"rc": res.returncode, "out": (res.stdout + res.stderr).strip()[-1500:]}
    man["status"] = "ejected" if res.returncode == 0 and not mounted() else "eject failed"
    save(man)
    print("\n" + man["eject"]["out"])
    print(f"\nunplug: {man['status']}. Manifest {f.name} ({len(man['stopped'])} stopped, "
          f"{len(man['sessions'])} dependent session(s)).")
    return 0 if man["status"] == "ejected" else 1


def message(s: dict, man: dict) -> str:
    stopped = {x["pid"]: x for x in man["stopped"]}
    lines = [f"The SanDisk is back (replugged {time.strftime('%H:%M')}). Rik ran /unplug at {man['at'][11:16]}; "
             f"this is /replug picking your work back up."]
    for r in man["holders"]:
        if r["pid"] in s["processes"] and r["pid"] in stopped:
            lines.append(f"- Stopped: {r['kind']} '{r['name']}' (pid {r['pid']}), cwd {r['cwd'] or '?'}, "
                         f"command: {r['cmd'][:300]}")
    if s["queue"]:
        lines.append("- Render queue jobs of yours that wait on the drive: " + ", ".join(s["queue"])
                     + ". The queue is resumed; jobs that were waiting start by themselves. A job that was stopped "
                       "mid-render needs to be queued again.")
    lines.append("Re-run what was stopped if you still need it (a background waiter or server you started), then carry on "
                 "with your task. If nothing of yours needs the drive any more, reply in one line and continue.")
    return "\n".join(lines)


def replug(a) -> int:
    man = latest()
    if not man:
        print("replug: no unplug manifest found")
        return 1
    deadline = time.time() + a.wait
    while not mounted() and time.time() < deadline:
        time.sleep(2)
    if not mounted():
        print(f"replug: {VOL} is not mounted yet. Plug it in (or unlock it) and run again.")
        return 2
    res = subprocess.run(["bash", str(EJECT), "--resume"], capture_output=True, text=True, timeout=120)
    reopened = []
    for r in man["holders"]:
        if r["kind"] == "app" and r.get("app_path") and any(x["pid"] == r["pid"] for x in man["stopped"]):
            docs = [p for p in r.get("files", []) if os.path.isfile(p)][:3]
            ok = subprocess.run(["/usr/bin/open", "-a", r["app_path"], *docs], capture_output=True).returncode == 0
            reopened.append({"app": r["name"], "files": docs, "ok": ok})
    procs = machine.processes()
    machine.classify(procs)
    live = {s["id"] for s in machine.sessions(procs, 30) if s["id"]}
    msgs = [{"session_id": s["id"], "title": s["title"], "live": s["id"] in live, "message": message(s, man)}
            for s in man["sessions"]]
    orphans = [{"name": r["name"], "cwd": r["cwd"], "cmd": r["cmd"]} for r in man["holders"]
               if r["kind"] not in ("system", "app") and not r["owner"]["id"]
               and any(x["pid"] == r["pid"] for x in man["stopped"])]
    man.update(status="replugged", replugged_at=time.strftime("%Y-%m-%d %H:%M:%S"), reopened=reopened,
               queue_resume=(res.stdout + res.stderr).strip())
    save(man)
    out = {"manifest": man["id"], "queue": man["queue_resume"], "reopened": reopened, "messages": msgs,
           "orphans": orphans}
    if a.json:
        print(json.dumps(out, indent=1))
    else:
        print(f"replug: drive mounted. {man['queue_resume']}")
        for x in reopened:
            print(f"  reopened {x['app']} {'ok' if x['ok'] else 'FAILED'} {' '.join(x['files'])}")
        for m in msgs:
            print(f"  message for {m['title']} ({m['session_id']}, {'live' if m['live'] else 'not running'})")
        for o in orphans:
            print(f"  no session owned: {o['name']} in {o['cwd']}: {o['cmd'][:160]}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "last"):
        sub.add_parser(name).add_argument("--json", action="store_true")
    u = sub.add_parser("unplug")
    u.add_argument("--stop-renders", action="store_true")
    u.add_argument("--include-protected", action="store_true")
    u.add_argument("--dry-run", action="store_true")
    u.add_argument("--json", action="store_true")
    r = sub.add_parser("replug")
    r.add_argument("--wait", type=int, default=60)
    r.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if a.cmd == "plan":
        pl = plan()
        print(json.dumps(pl, indent=1)) if a.json else show(pl)
        return 0
    if a.cmd == "last":
        man = latest()
        print(json.dumps(man, indent=1) if man else "no unplug manifest yet")
        return 0
    return unplug(a) if a.cmd == "unplug" else replug(a)


if __name__ == "__main__":
    sys.exit(main())
