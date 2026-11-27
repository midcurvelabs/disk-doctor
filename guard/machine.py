"""Memory side of the machine guard: pressure, swap, process groups, Claude sessions, servers nobody is using.

Read only, except stop() at the bottom, which only acts on a kind listed in config.json "approved_stop_kinds".
Command lines and process environments can hold tokens. Nothing here stores or prints them: processes get short
labels, and the only environment value ever read out is CLAUDE_CODE_HOST_SESSION_ID.
"""
from __future__ import annotations

import glob
import json
import os
import re
import signal
import subprocess
import time
from pathlib import Path

HOME = Path.home()
GB = 1024 ** 3
SESSIONS_DIR = HOME / "Library/Application Support/Claude/claude-code-sessions"
PRESSURE = {1: "normal", 2: "warning", 4: "critical"}

GROUPS = {  # id -> name in output
    "claude": "Claude sessions and their tool servers",
    "claude-app": "Claude desktop app",
    "server": "dev and Studio servers",
    "headless": "headless browsers",
    "render": "renders, ffmpeg and builds",
    "browser": "web browsers",
    "other": "everything else",
}

RENDER = re.compile(r"(^|/)ffmpeg(\s|$)|render_queue\.sh (run|hold)\b|render_talkinghead|remotion(\.js)? (render|still)\b"
                    r"|hyperframes(@[0-9.]+)?(\.js|/dist/cli\.js)? render\b|batch_render\.py|make_reel\.sh|render_batch\.sh"
                    r"|(^|/)(rustc|xcodebuild|swift-build|swift-frontend)(\s|$)|(^|/)cargo(-tauri)? (build|test|run|check|clippy|tauri)\b")
HEADLESS = re.compile(r"chrome-headless-shell|--headless(=\w+)?(\s|$)|HeadlessChrome|ms-playwright")
SERVER = re.compile(
    r"(?:^|[\s/])(next-server|next(?:\.js)? (?:dev|start)\b|vite(?:\.js)?(?: dev| preview| --|$)|astro(?:\.js)? (?:dev|preview)\b|"
    r"hyperframes(?:@[0-9.]+)?(?:\.js|/dist/cli\.js)? (?:preview|studio)\b|remotion(?:\.js)? studio\b|wrangler(?:\.js)? (?:pages )?dev\b|"
    r"-m http\.server\b|http-server\b|uvicorn\b|nodemon\b|webpack(?:-dev-server| serve)\b|"
    r"(?:npm|pnpm|yarn|bun) (?:run )?(?:dev|studio)\b)")
CLAUDE_SESSION = re.compile(r"claude\.app/Contents/MacOS/claude --output-format")
CLAUDE_TOOL = re.compile(r"mcp-remote|mcp-server|/\.paper/bin/paper mcp|[-/_ ]mcp(\s|$|\.js|\.py)|chrome-native-host")
BROWSER = re.compile(r"/(Dia|Google Chrome|Safari|Arc|Brave Browser|Firefox|Microsoft Edge)\.app/|com\.apple\.WebKit")


def sh(*cmd: str, timeout: int = 40) -> str:
    try:
        return subprocess.run(list(cmd), capture_output=True, text=True, errors="replace", timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


# ---------------------------------------------------------------- whole machine (fast: under 0.1 s)
def quick() -> dict:
    """Swap and memory pressure. DISK_GUARD_FAKE_SWAP_GB (a number, or a file holding one, so a test can change it while
    a job waits) and DISK_GUARD_FAKE_PRESSURE (1, 2 or 4) are for tests."""
    out = sh("/usr/sbin/sysctl", "-n", "vm.swapusage", "kern.memorystatus_vm_pressure_level",
             "kern.memorystatus_level", "hw.memsize").splitlines()
    swap, total, level, free_pct, ram = -1.0, -1.0, 1, -1, 0
    try:
        unit = {"K": 1 / 1024 ** 2, "M": 1 / 1024, "G": 1.0}
        nums = dict(re.findall(r"(total|used) = ([0-9.]+[KMG])", out[0]))
        total, swap = (float(nums[k][:-1]) * unit[nums[k][-1]] for k in ("total", "used"))
        level, free_pct, ram = int(out[1]), int(out[2]), round(int(out[3]) / GB)
    except (IndexError, KeyError, ValueError):
        pass
    fake_swap, fake_level = os.environ.get("DISK_GUARD_FAKE_SWAP_GB"), os.environ.get("DISK_GUARD_FAKE_PRESSURE")
    if fake_swap:
        swap = float(Path(fake_swap).read_text()) if os.path.isfile(fake_swap) else float(fake_swap)
    if fake_level:
        level = int(fake_level)
    return {"swap_used_gb": round(swap, 1), "swap_total_gb": round(total, 1), "pressure": level,
            "pressure_name": PRESSURE.get(level, str(level)), "free_pct": free_pct, "ram_gb": ram}


def power() -> dict:
    """Power source and battery (pmset, about 0.04 s). Why (27 Nov 2026): 8 of the 13 real render failures in the guard's
    first day were the Mac sleeping on battery (lid closed, or the battery at 3%), none were memory.
    DISK_GUARD_FAKE_POWER ("battery,24" or "ac,80") is for tests."""
    fake = os.environ.get("DISK_GUARD_FAKE_POWER")
    if fake:
        src, _, pct = fake.partition(",")
        return {"source": src, "pct": int(pct) if pct else None, "state": "fake", "remaining": ""}
    out = sh("/usr/bin/pmset", "-g", "batt")
    source = "battery" if "Battery Power" in out else "ac" if "AC Power" in out else "unknown"
    m = re.search(r"(\d+)%;\s*([^;]+);\s*(\d+:\d+)?", out)
    return {"source": source, "pct": int(m.group(1)) if m else None, "state": m.group(2).strip() if m else "",
            "remaining": (m.group(3) or "") if m else ""}


def power_warnings(pw: dict, queue_active: bool, cfg: dict) -> list[str]:
    """On battery: always say so while renders are queued, and below battery_warn_pct even when none are."""
    if pw.get("source") != "battery":
        return []
    pct = pw.get("pct")
    low = pct is not None and pct < cfg.get("battery_warn_pct", 30)
    if not (low or queue_active):
        return []
    return [f"on battery {pct}%: plug in before a render (a closed lid or a flat battery sleeps the Mac and kills it)"]


def settled(mem: dict, limit: int, pause: float = 2.0) -> dict:
    """macOS can flip to "warning" for a few seconds, for example while many processes start and stop (seen 26 Nov at
    8.6 GB swap, gone seconds later). A warning counts only if it holds across three readings; critical counts at once."""
    for _ in range(2):
        if not limit <= mem["pressure"] < 4:
            break
        time.sleep(pause)
        again = quick()
        if again["pressure"] < mem["pressure"]:
            mem = again
    return mem


# ---------------------------------------------------------------- processes
def seconds(t: str) -> float:
    """ps time formats: [[dd-]hh:]mm:ss(.cc)."""
    days, _, rest = t.rpartition("-")
    out = 0.0
    for part in rest.split(":"):
        out = out * 60 + float(part)
    return out + 86400 * int(days or 0)


def footprints() -> dict[int, int]:
    """Memory footprint per pid as Activity Monitor counts it: includes compressed and swapped pages, which RSS
    leaves out. On this Mac RSS summed to 6.8 GB while swap alone held 8.7 GB."""
    out, unit = {}, {"B": 1, "K": 1024, "M": 1024 ** 2, "G": GB}
    for line in sh("/usr/bin/top", "-l", "1", "-n", "3000", "-stats", "pid,mem").partition("\nPID")[2].splitlines()[1:]:
        m = re.match(r"\s*(\d+)\*?\s+([0-9.]+)([BKMG])", line)
        if m:
            out[int(m.group(1))] = int(float(m.group(2)) * unit[m.group(3)])
    return out


def processes() -> dict[int, dict]:
    procs = {}
    for line in sh("/bin/ps", "-axo", "pid=,ppid=,rss=,time=,etime=,command=").splitlines():
        parts = line.split(None, 5)
        if len(parts) == 6:
            pid = int(parts[0])
            procs[pid] = {"pid": pid, "ppid": int(parts[1]), "rss": int(parts[2]) * 1024, "cpu_s": seconds(parts[3]),
                          "age_s": seconds(parts[4]), "cmd": parts[5]}
    foot = footprints()
    for pid, p in procs.items():
        p["mem"] = foot.get(pid, p["rss"])
    return procs


def own_kind(cmd: str) -> str | None:
    """What a process is by its own command line. None: it belongs to whatever started it."""
    program = os.path.basename(cmd.split(" ", 1)[0])
    if program in ("zsh", "bash", "sh", "-zsh", "disclaimer", "caffeinate", "login") and "render_queue.sh " not in cmd:
        return None
    if CLAUDE_SESSION.search(cmd):
        return "claude"
    if RENDER.search(cmd):
        return "render"
    if HEADLESS.search(cmd):
        return "headless"
    if SERVER.search(cmd):
        return "server"
    if CLAUDE_TOOL.search(cmd):
        return "claude"
    if "/Applications/Claude.app/" in cmd:
        return "claude-app"
    if BROWSER.search(cmd):
        return "browser"
    return None


def classify(procs: dict[int, dict]) -> None:
    """Sets p["group"] and p["root"] (the top process of the same group above it). A render's headless Chrome counts as
    render; a server started from a Claude session counts as server, not as Claude."""
    own = {pid: own_kind(p["cmd"]) for pid, p in procs.items()}
    for pid, p in procs.items():
        chain, cur, seen = [], pid, set()
        while cur in procs and cur not in seen and cur > 1:
            seen.add(cur)
            chain.append(cur)
            cur = procs[cur]["ppid"]
        kinds = [(c, own[c]) for c in chain if own[c]]
        if any(k == "render" for _c, k in kinds):
            group = "render"
        elif kinds:
            group = kinds[0][1]
            if group == "claude-app" and any(k == "claude" for _c, k in kinds):
                group = "claude"
        else:
            group = "other"
        p["group"] = group
        p["root"] = next((c for c, k in reversed(kinds) if k == group), pid)


def group_totals(procs: dict[int, dict]) -> dict[str, dict]:
    out = {g: {"count": 0, "mem_gb": 0.0, "rss_gb": 0.0} for g in GROUPS}
    for p in procs.values():
        g = out[p["group"]]
        g["count"] += 1
        g["mem_gb"] += p["mem"] / GB
        g["rss_gb"] += p["rss"] / GB
    return {k: {"count": v["count"], "mem_gb": round(v["mem_gb"], 1), "rss_gb": round(v["rss_gb"], 1)}
            for k, v in out.items()}


APP_NAME = re.compile(r"/Applications/(?:Utilities/)?([^/]+)\.app/")


def top_apps(procs: dict[int, dict], n: int = 4) -> list[dict]:
    """The biggest ordinary apps (not Claude), for "what could be quit"."""
    tot: dict[str, int] = {}
    for p in procs.values():
        m = APP_NAME.search(p["cmd"])
        if m and p["group"] in ("browser", "other"):
            tot[m.group(1)] = tot.get(m.group(1), 0) + p["mem"]
    return [{"app": k, "mem_gb": round(v / GB, 1)} for k, v in sorted(tot.items(), key=lambda kv: -kv[1])[:n]]


# ---------------------------------------------------------------- Claude sessions
def host_session_id(pid: int) -> str | None:
    """The app session a process was started from. Reads the environment and keeps only this one id."""
    m = re.search(r"(?:^|\s)CLAUDE_CODE_HOST_SESSION_ID=(local_[0-9a-f-]+)",
                  sh("/bin/ps", "-E", "-o", "command=", "-p", str(pid)))
    return m.group(1) if m else None


def session_meta(sid: str) -> dict:
    for f in glob.glob(str(SESSIONS_DIR / "*" / "*" / f"{sid}.json")):
        try:
            d = json.loads(Path(f).read_text())
        except (OSError, ValueError):
            continue
        return {"title": d.get("title") or "untitled", "archived": bool(d.get("isArchived")),
                "cli": d.get("cliSessionId"), "last_ms": d.get("lastActivityAt") or 0}
    return {}


def transcript_mtime(cli: str | None) -> float:
    if not cli:
        return 0.0
    base = str(HOME / ".claude/projects/*" / cli)
    times = []
    for f in glob.glob(base + ".jsonl") + glob.glob(base + "/subagents/*.jsonl"):
        try:
            times.append(os.path.getmtime(f))
        except OSError:
            pass
    return max(times, default=0.0)


def sessions(procs: dict[int, dict], idle_min: float) -> list[dict]:
    """One row per live Claude session process. A session with a render or ffmpeg under it is busy, not idle."""
    kids: dict[int, list[int]] = {}
    for p in procs.values():
        kids.setdefault(p["ppid"], []).append(p["pid"])
    out, now = [], time.time()
    for p in procs.values():
        if not CLAUDE_SESSION.search(p["cmd"]) or os.path.basename(p["cmd"].split(" ", 1)[0]) == "disclaimer":
            continue
        tree, stack = [], [p["pid"]]
        while stack:
            cur = stack.pop()
            tree.append(cur)
            stack.extend(kids.get(cur, []))
        sid = host_session_id(p["pid"])
        meta = session_meta(sid) if sid else {}
        last = max(meta.get("last_ms", 0) / 1000, transcript_mtime(meta.get("cli")))
        idle = (now - last) / 60 if last else None
        busy = any(procs[c]["group"] == "render" for c in tree)
        mine = [c for c in tree if procs[c]["group"] == "claude"]
        out.append({"pid": p["pid"], "id": sid, "title": meta.get("title", "unknown session"),
                    "archived": meta.get("archived", False), "idle_min": None if idle is None else round(idle),
                    "idle": bool(idle is not None and idle >= idle_min and not busy), "busy_render": busy,
                    "mem_gb": round(sum(procs[c]["mem"] for c in mine) / GB, 2)})
    return sorted(out, key=lambda s: -(s["idle_min"] or 0))


# ---------------------------------------------------------------- servers and headless browsers nobody is using
def ports() -> tuple[dict[int, set[int]], list[tuple[int, int, str, int]]]:
    """({pid: listening ports}, [(pid, local port, remote host, remote port) of every open connection])."""
    listen: dict[int, set[int]] = {}
    pid = 0
    for line in sh("/usr/sbin/lsof", "-w", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn").splitlines():
        if line[:1] == "p":
            pid = int(line[1:])
        elif line[:1] == "n" and line.rsplit(":", 1)[-1].isdigit():
            listen.setdefault(pid, set()).add(int(line.rsplit(":", 1)[-1]))
    conns = []
    for line in sh("/usr/sbin/lsof", "-w", "-nP", "-iTCP", "-sTCP:ESTABLISHED", "-Fpn").splitlines():
        if line[:1] == "p":
            pid = int(line[1:])
            continue
        m = re.match(r"n.*:(\d+)->(.*):(\d+)$", line)
        if m:
            conns.append((pid, int(m.group(1)), m.group(2), int(m.group(3))))
    return listen, conns


def used_from_outside(tree: set[int], tree_ports: list[int], conns) -> bool:
    """A connection to one of the tree's ports from a process outside the tree, or from another machine. A Studio's own
    headless browser talking to it does not count."""
    for pid, local, host, remote in conns:
        if pid not in tree and remote in tree_ports:
            return True
        if pid in tree and local in tree_ports and host not in ("127.0.0.1", "[::1]"):
            return True
    return False


def cwd_of(pid: int) -> str:
    m = re.search(r"^n(.*)$", sh("/usr/sbin/lsof", "-w", "-a", "-p", str(pid), "-d", "cwd", "-Fn"), re.M)
    return m.group(1) if m else ""


def short_label(cmd: str, group: str) -> str:
    """A name built only from known words, never from the arguments."""
    if group == "headless":
        return "headless browser"
    m = SERVER.search(cmd)
    if not m:
        return "server"
    words = m.group(1).replace(".js", "").replace("/dist/cli", "").split()
    return " ".join(words[:3 if words[0] in ("npm", "pnpm", "yarn", "bun") else 2]).rstrip(" -")


def candidates(procs: dict[int, dict], live: list[dict], cfg: dict, watch: dict) -> tuple[list[dict], dict]:
    """Every dev server, Studio instance and headless browser, as a tree, with why it may be unused. A headless browser
    started by a server belongs to that server's tree.

    watch is {key: {cpu_s, at, quiet_since}} from the previous check; the returned dict replaces it. "Quiet" means
    under quiet_cpu_pct of one core and no connection from outside since quiet_since, so it only counts time the guard
    saw.
    """
    trees: dict[int, list[int]] = {}
    for p in procs.values():
        if p["group"] not in ("server", "headless"):
            continue
        top, cur, seen = p["pid"], p["pid"], set()
        while cur in procs and cur not in seen and cur > 1:
            seen.add(cur)
            if procs[cur]["group"] in ("server", "headless"):
                top = cur
            cur = procs[cur]["ppid"]
        trees.setdefault(top, []).append(p["pid"])
    listen, conns = ports()
    live_ids = {s["id"] for s in live if s["id"]}
    protected_ports = {int(k): v for k, v in cfg["protected_ports"].items()}
    now, new_watch, out = time.time(), {}, []
    for root, members in trees.items():
        p = procs[root]
        tree_ports = sorted({n for m in members for n in listen.get(m, ())})
        cpu = sum(procs[m]["cpu_s"] for m in members)
        # The same pid and about the same start time is the same process. The start estimate moves with how long a check
        # takes (seconds, more on a busy machine), so it is compared with a margin and never put in the key.
        key, start = str(root), now - p["age_s"]
        old = watch.get(key)
        if old and abs(old.get("start", 0) - start) > 180:
            old = None
        in_use = used_from_outside(set(members), tree_ports, conns)
        quiet_since, entry = now, {"cpu_s": cpu, "at": now, "quiet_since": now}
        if old:
            wall = now - old["at"]
            if wall < 60:                       # too short to judge: keep the previous sample as it is
                quiet_since, entry = old["quiet_since"], old
            elif max(cpu - old["cpu_s"], 0) / wall * 100 < cfg["quiet_cpu_pct"]:
                quiet_since = entry["quiet_since"] = old["quiet_since"]
        if in_use:
            quiet_since, entry = now, {**entry, "quiet_since": now}
        new_watch[key] = {**entry, "start": start}
        sid = None
        for pid in [root, *members, p["ppid"]]:
            if pid > 1:
                sid = host_session_id(pid)
            if sid:
                break
        if sid is None:
            owner, state = "no Claude session recorded", "unknown"
        else:
            meta = session_meta(sid)
            # The app also shuts an idle session's process down; it can be resumed. Only "archived" is surely over.
            state = "archived" if meta.get("archived") else "running" if sid in live_ids else "not running"
            owner = f"session '{meta.get('title', sid)}' ({state})"
        lost_parent = p["ppid"] == 1
        where = cwd_of(root).replace(str(HOME) + "/Documents/rik-code/projects/", "").replace(str(HOME), "~")
        protected = next((protected_ports[n] for n in tree_ports if n in protected_ports), None)
        quiet_h = (now - quiet_since) / 3600
        long_quiet = quiet_h >= cfg["idle_hours"]
        kind = None
        if not protected and not in_use:
            if p["group"] == "headless":
                if lost_parent and p["age_s"] > 600:    # with a live parent, something is still driving it
                    kind = "orphan-headless"
            elif state == "archived" or (state == "not running" and quiet_h * 60 >= cfg["ended_quiet_min"]):
                kind = "ended-session-servers"
            elif long_quiet:
                kind = "idle-servers"
        out.append({"pid": root, "group": p["group"], "label": short_label(p["cmd"], p["group"]), "where": where,
                    "ports": tree_ports, "processes": len(members),
                    "mem_gb": round(sum(procs[m]["mem"] for m in members) / GB, 2),
                    "rss_gb": round(sum(procs[m]["rss"] for m in members) / GB, 2),
                    "age_h": round(p["age_s"] / 3600, 1), "lifetime_cpu_pct": round(cpu / max(p["age_s"], 1) * 100, 1),
                    "quiet_h": round(quiet_h, 1), "connected": in_use, "owner": owner, "owner_state": state,
                    "lost_parent": lost_parent, "protected": protected, "kind": kind, "pids": sorted(members),
                    "key": key})
    return sorted(out, key=lambda c: -c["mem_gb"]), new_watch


STOP_KINDS = {
    "orphan-headless": "headless browsers whose parent process is gone, older than 10 min, nothing connected to them",
    "ended-session-servers": "dev and Studio servers whose Claude session is archived, or has no process and the server "
                             "has been quiet for ended_quiet_min",
    "idle-servers": "dev and Studio servers with no outside connection and almost no CPU for idle_hours, as seen by "
                    "the guard",
}


def stop_row(row: dict, cfg: dict, log=print, tag: str = "stop") -> tuple[int, str | None]:
    """SIGTERM every process of one candidate tree, after the re-checks every stop goes through: the pid must still be
    the same program, the tree must not sit on a protected port and nothing may be connected to it now. Returns
    (processes asked to quit, why it was left alone or None). Never force-kills."""
    fresh = processes()          # the pid must still be the same program before any signal
    classify(fresh)
    listen, conns = ports()
    tree_ports = sorted({n for pid in row["pids"] for n in listen.get(pid, ())})
    if any(str(n) in cfg["protected_ports"] for n in tree_ports):
        log(f"{tag}: left {row['label']} alone, it is on a protected port")
        return 0, "it is on a protected port"
    if used_from_outside(set(row["pids"]), tree_ports, conns):
        log(f"{tag}: left {row['label']} alone, something is connected to it now")
        return 0, "something is connected to it now"
    stopped = 0
    for pid in row["pids"]:
        p = fresh.get(pid)
        if not p or p["group"] != row["group"] or pid == os.getpid():
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            stopped += 1
        except (ProcessLookupError, PermissionError) as err:
            log(f"{tag}: pid {pid}: {err}")
    log(f"{tag}: asked {row['label']} ({row['where']}, {row['mem_gb']} GB) to quit")
    return stopped, None


def stop(rows: list[dict], kind: str, cfg: dict, log=print) -> int:
    """SIGTERM every process of the candidates of one approved kind. Never force-kills, never touches a protected
    tree, a Claude session or a render."""
    if kind not in cfg["approved_stop_kinds"]:
        raise PermissionError(f"'{kind}' is not in approved_stop_kinds")
    stopped = 0
    for row in rows:
        if row["kind"] != kind or row["protected"]:
            continue
        stopped += stop_row(row, cfg, log, f"stop {kind}")[0]
    return stopped


# ---------------------------------------------------------------- admission
def swap_over(mem: dict, cfg: dict) -> str | None:
    """The swap reason a heavy job should not start, or None. Since 27 Nov 2026 the swap limit can require memory
    pressure too (`swap_needs_pressure`): on this Mac swap of 8 to 12 GB with pressure normal ran renders fine, so swap
    alone refuses only at `swap_hard_gb`."""
    swap, limit, hard = mem["swap_used_gb"], cfg["swap_limit_gb"], cfg.get("swap_hard_gb", 64)
    if swap >= hard:
        return f"swap {swap} GB (hard limit {hard})"
    # swap here swings 3 to 6 GB within 2 minutes: the limit counts only when it held for swap_hold_s (the lowest
    # reading in that window, kept by the 20-second tick; without readings the current value counts)
    held = min(swap, mem.get("swap_held_gb", swap))
    if held >= limit:
        if not cfg.get("swap_needs_pressure"):
            hold = cfg.get("swap_hold_s", 0)
            return f"swap {swap} GB (limit {limit}" + (f", held {hold // 60:g} min)" if hold and "swap_held_gb" in mem
                                                       else ")")
        if mem["pressure"] >= 2:
            return f"swap {swap} GB with pressure {mem['pressure_name']} (limit {limit} with pressure warning)"
    return None


def blockers(mem: dict, free_gb: float, cfg: dict) -> list[str]:
    """Why a heavy job should not start now. Empty list: go."""
    out = []
    swap = swap_over(mem, cfg)
    if swap:
        out.append(swap)
    if mem["pressure"] >= cfg["pressure_limit"]:
        out.append(f"memory pressure {mem['pressure_name']}")
    if free_gb < cfg["heavy_min_free_gb"]:
        out.append(f"{free_gb:.1f} GB disk free (limit {cfg['heavy_min_free_gb']})")
    return out


def memory_over(mem: dict, cfg: dict) -> bool:
    """Memory alone (not disk) holds heavy jobs back: the memory notification and auto-stop use this."""
    return swap_over(mem, cfg) is not None or mem["pressure"] >= cfg["pressure_limit"]


def warnings(mem: dict, free_gb: float, cfg: dict) -> list[str]:
    """The band before a refusal: heavy jobs still start, the line and Disk Doctor say what is getting close."""
    out = []
    swap, warn = mem["swap_used_gb"], cfg.get("swap_warn_gb", cfg["swap_limit_gb"])
    if swap >= warn and swap_over(mem, cfg) is None:
        out.append(f"swap {swap} GB (warn at {warn}, refused at {cfg['swap_limit_gb']}"
                   + (" with pressure warning" if cfg.get("swap_needs_pressure") else "") + ")")
    if 2 <= mem["pressure"] < cfg["pressure_limit"]:
        out.append(f"pressure {mem['pressure_name']}")
    if cfg["heavy_min_free_gb"] <= free_gb < cfg.get("heavy_warn_free_gb", 0):
        out.append(f"{free_gb:.1f} GB disk free (warn under {cfg['heavy_warn_free_gb']}, refused under "
                   f"{cfg['heavy_min_free_gb']})")
    return out


BROWSERS = ("Google Chrome", "Chrome", "Dia", "Safari", "Arc", "Firefox", "Brave Browser", "Microsoft Edge", "Comet")


def free_it(snap: dict, free_gb: float, cfg: dict) -> str:
    """The one thing that would let held jobs start: the smallest single step that frees enough, safe steps first.
    Empty when nothing holds them. Memory numbers are the guard's footprint per process; swap falls by about what a
    quit app had swapped out, so this is a good guess, not a promise."""
    out_of_disk = free_gb < cfg["heavy_min_free_gb"]
    swap = snap.get("swap_used_gb", 0)
    gap = swap - cfg["swap_limit_gb"] + 0.5 if swap_over(snap, cfg) else (1.0 if snap.get("pressure", 1) >= cfg["pressure_limit"] else 0)
    if gap <= 0:
        return f"free {cfg['heavy_min_free_gb'] - free_gb + 2:.0f} GB of disk (Disk Doctor, Disk tab)" if out_of_disk else ""
    options = []
    spare = unused(snap.get("background", []))
    if spare:
        options.append((0, sum(c["mem_gb"] for c in spare), f"stop {len(spare)} unused background process(es) "
                        f"({', '.join(c['label'] for c in spare[:2])})"))
    idle = [s for s in snap.get("sessions", []) if s.get("idle")]
    if idle:
        options.append((0, sum(s["mem_gb"] for s in idle), f"archive {len(idle)} idle Claude session(s)"))
    for a in snap.get("apps", []):
        if a["mem_gb"] >= 0.5:
            verb = "close tabs in or quit" if a["app"] in BROWSERS else "quit"
            options.append((1, a["mem_gb"], f"{verb} {a['app'].replace('Google ', '')}"))
    if not options:
        return "nothing safe to name, check Activity Monitor"
    enough = sorted((o for o in options if o[1] >= gap), key=lambda o: (o[0], o[1]))
    pick = enough[0] if enough else max(options, key=lambda o: o[1])
    text = f"{pick[2]}: {pick[1]:.1f} GB"
    return text + ("" if enough else f" (needs about {gap:.1f} GB)")


def names(rows: list[str], n: int = 3) -> str:
    return ", ".join(f"'{r[:40]}'" for r in rows[:n]) + (f" and {len(rows) - n} more" if len(rows) > n else "")


def unused(rows: list[dict]) -> list[dict]:
    """Background trees worth giving up first: not protected, nothing connected, and either of a stop kind or a server
    that is hours old and has hardly used the CPU in its whole life. Advice only; stop() uses the kinds alone."""
    return [c for c in rows if not c["protected"] and not c["connected"]
            and (c["kind"] or (c["group"] == "server" and c["lifetime_cpu_pct"] < 0.2 and c["age_h"] >= 2))]


def verdict(c: dict, spare: set[int]) -> str:
    """One line on what the guard thinks of a background tree (guard.py orphans prints it; status.json carries it)."""
    if c["protected"]:
        return f"PROTECTED, never stopped ({c['protected']})"
    if c["connected"]:
        return "in use: something is connected to it"
    if c["kind"]:
        return f"would stop under '{c['kind']}'"
    if c["pid"] in spare:
        return f"looks unused, not proven yet (the guard has seen it quiet {c['quiet_h']} h)"
    return f"left alone (quiet {c['quiet_h']} h as seen by the guard)"


def stop_first(snap: dict) -> str:
    """What to give up first: leftovers or idle sessions (the bigger first), then the biggest ordinary app."""
    safe = []
    spare = unused(snap["background"])
    if spare:
        gb = sum(c["mem_gb"] for c in spare)
        what = ", ".join(f"{c['label']} in {c['where'].rsplit('/', 1)[-1]} (pid {c['pid']})" for c in spare[:3])
        safe.append((gb, f"unused background processes, {gb:.1f} GB: {what}"))
    idle = [s for s in snap["sessions"] if s["idle"]]
    if idle:
        gb = sum(s["mem_gb"] for s in idle)
        safe.append((gb, f"archive {len(idle)} idle Claude session(s), {gb:.1f} GB: {names([s['title'] for s in idle])}"))
    picks = [text for _gb, text in sorted(safe, reverse=True)]
    app = next((a for a in snap["apps"] if a["mem_gb"] >= 1), None)
    if app and sum(g for g, _t in safe) < 2:
        picks.append(f"close tabs in or quit {app['app']}, {app['mem_gb']} GB")
    return "; then ".join(picks) or "nothing safe to name, check Activity Monitor"


def snapshot(cfg: dict, watch: dict) -> tuple[dict, dict]:
    """The full memory picture (about 2 to 5 s)."""
    procs = processes()
    classify(procs)
    live = sessions(procs, cfg["session_idle_min"])
    rows, new_watch = candidates(procs, live, cfg, watch)
    return {**quick(), "groups": group_totals(procs), "apps": top_apps(procs), "sessions": live,
            "background": rows}, new_watch
