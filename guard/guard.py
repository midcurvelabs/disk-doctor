#!/usr/bin/env python3
"""Memory commands of the machine guard. Disk commands and the 2-minute check are in disk_guard.py.

  guard.py can-start heavy|server [--quick]   exit 0 = go. Exit 75 = do not, with one line saying what to stop first
  guard.py heavy "<label>" [--no-wait] [--wait-memory SECONDS] -- <command...>
        take the render queue's one heavy slot, then run. The queue holds every local job back while memory is over the
        limit (render_queue.sh asks `can-start heavy --quick`). The command's exit code passes through; --no-wait exits
        75 instead of waiting.
  guard.py mem                        swap, pressure, memory per group
  guard.py sessions                   live Claude sessions, longest idle first
  guard.py orphans                    dev servers, Studios and headless browsers, with owner and RAM (read only)
  guard.py stop <kind> [--run]        dry run; --run only works for a kind in config.json "approved_stop_kinds"
  guard.py stop-pid PID [--json]      Rik's Stop button: one background tree by its root pid (agents never call it)
  guard.py hook                       PreToolUse hook: reads the event on stdin, exit 2 refuses a heavy command
  guard.py wait-for job|file|mount|heavy|pid [TARGET] [--until start|done|gone] [--timeout 12h] [--stable 10s]
        the one approved way to wait (27 Nov 2026): start it ONCE with run_in_background and end the turn; it exits
        when the condition holds (0), the job gave up or failed (3), on timeout (4) or a signal (143), and the app
        wakes the session. Examples: wait-for job 'rikgpt|115-claude-learns-my-notes|intake cfr' --until done;
        wait-for file ~/x/out.mp4 --stable 10s; wait-for mount sandisk; wait-for heavy; wait-for pid 4242
  guard.py override [MINUTES|off] [--why "<Rik's words>"]   the one override: heavy jobs go through for MINUTES
        (refusals become warnings, the disk floor still holds), logged; no argument shows it. Only on Rik's word.

Labels for `heavy` follow render_queue.sh: "<project>|<clip>|<part>".
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import disk_guard  # noqa: E402
import machine  # noqa: E402
import waits  # noqa: E402

REFUSED = 75        # EX_TEMPFAIL, the same code as render_queue.sh --no-wait
QUEUE_SH = Path.home() / "Documents/rik-code/projects/clip-desk/render_queue.sh"
# The per-command `# guard-ok:` comment is retired (27 Nov 2026, Rik: one override, never a hidden one). The hook no longer
# honours it; `guard.py override` is the switch.


# ---------------------------------------------------------------- admission
def admission() -> tuple[list[str], dict]:
    """(why not, the quick measurement). Under 0.2 s."""
    cfg = disk_guard.config()
    m = disk_guard.measure(cfg)
    return m["blockers"], m


def process_picture(m: dict) -> dict | None:
    """Sessions and background processes: from the state file when the 2-minute check wrote it lately (instant), else
    measured now (2 s, more on a busy machine)."""
    path = disk_guard.STATE / "status.json"
    try:
        if time.time() - path.stat().st_mtime < 180:
            mem = json.loads(path.read_text())["mem"]
            if "sessions" in mem:
                return mem
    except (OSError, ValueError, KeyError):
        pass
    mem = disk_guard.full(disk_guard.config(), m)["mem"]
    return mem if "sessions" in mem else None


def refusal(why: list[str], m: dict, quick: bool = False) -> str:
    line = f"REFUSED: {', '.join(why)}."
    if quick:
        return line + " For what to stop: guard.py can-start heavy"
    mem = process_picture(m)
    if mem is None:
        return line + " Could not list processes, check Activity Monitor."
    free = machine.free_it(mem, m["free_gb"], disk_guard.config())
    return line + (f" Frees it: {free}." if free else "") + f" Stop first: {machine.stop_first(mem)}."


def quick_free_it(m: dict) -> str:
    """The one thing that frees held jobs, from the last process picture (no new measurement: the queue asks often)."""
    try:
        prev = json.loads((disk_guard.STATE / "status.json").read_text())
        mem = prev["mem"]
        if "apps" not in mem or time.time() - prev.get("procs_t", 0) > 900:
            return ""
        return machine.free_it({**mem, **m["mem"]}, m["free_gb"], disk_guard.config())
    except (OSError, ValueError, KeyError):
        return ""


def cmd_can_start(a) -> int:
    why, m = admission()
    # render_queue.sh asks with --quick once a job is first in line with a free slot: a no here means it waits on us
    ticket = None
    if a.quick and (why or (disk_guard.STATE / "waits").is_dir()):
        try:
            ticket = waits.caller_ticket()
        except Exception:                     # reporting must never break the queue
            ticket = None
    if not why:
        if ticket:
            waits.note_admitted(ticket)
        mem = m["mem"]
        note = f"; {', '.join(m['warnings'])}" if m.get("warnings") else ""
        print(f"OK: a {a.what} job may start (swap {mem['swap_used_gb']} GB, limit {m['swap_limit_gb']}; pressure "
              f"{mem['pressure_name']}; {m['free_gb']} GB disk free{note}).")
        return 0
    if a.quick:
        free = quick_free_it(m)
        line = f"REFUSED: {', '.join(why)}." + (f" Frees it: {free}." if free else "")
        if ticket:
            waits.note_wait(ticket, why, free)
            line += f" A session can wake on it: guard.py wait-for job '{ticket.get('label')}'"
        print(line)
        return REFUSED
    print(refusal(why, m, a.quick))
    return REFUSED


# ---------------------------------------------------------------- one heavy job at a time
def split_command(argv: list[str]) -> tuple[list[str], list[str]]:
    if "--" not in argv:
        return argv, []
    i = argv.index("--")
    return argv[:i], argv[i + 1:]


def cmd_heavy(a) -> int:
    if not a.command:
        print('usage: guard.py heavy "<label>" -- <command...>', file=sys.stderr)
        return 2
    admit = [sys.executable, "-B", str(HERE / "guard.py"), "admit", "--wait-memory", str(a.wait_memory), "--", *a.command]
    if os.environ.get("RENDER_QUEUE_HELD") == "1":                    # already inside a queue slot
        os.execv(admit[0], admit)
    env = dict(os.environ)
    # Rik, on the queue's CPU load guard: "is really holding me back". Memory is checked here instead.
    env.setdefault("RENDER_QUEUE_MAX_LOAD", "999")
    queue = ["/usr/bin/env", "bash", str(QUEUE_SH), "run", a.label, "--class", "heavy"]
    if a.no_wait:
        queue.append("--no-wait")
    os.execve(queue[0], [*queue, "--", *admit], env)


def cmd_admit(a) -> int:
    """Runs inside the slot: memory is judged when the job's turn comes, not when it was queued."""
    deadline = time.time() + a.wait_memory
    try:
        ticket = waits.caller_ticket()
    except Exception:
        ticket = None
    while True:
        why, m = admission()
        if not why:
            break
        if time.time() >= deadline:
            print("guard: " + refusal(why, m), file=sys.stderr)
            return REFUSED
        if ticket:
            waits.note_wait(ticket, why, quick_free_it(m))
        print(f"guard: waiting for memory, {', '.join(why)}", file=sys.stderr, flush=True)
        time.sleep(min(30, max(deadline - time.time(), 1)))
    if ticket:
        waits.note_admitted(ticket)
    os.execvp(a.command[0], a.command)


def cmd_wait_for(a) -> int:
    try:
        timeout = waits.parse_duration(a.timeout)
        stable = waits.parse_duration(a.stable) if a.stable else 0
    except ValueError as err:
        print(f"wait-for: {err}", file=sys.stderr)
        return 2
    if a.kind in ("job", "file", "pid") and not a.target:
        print(f"wait-for {a.kind} needs a target", file=sys.stderr)
        return 2
    until = a.until or ("gone" if a.kind == "mount" and a.target == "gone" else "start")
    target = "sandisk" if a.kind == "mount" and a.target in (None, "gone") else (a.target or "")
    return waits.wait_for(a.kind, target, until, timeout, stable, every_s=float(os.environ.get("GUARD_WAIT_EVERY_S", 5)),
                          out=lambda t: print(t, flush=True))


def cmd_override(a) -> int:
    by = a.by or os.environ.get("CLAUDE_CODE_HOST_SESSION_ID") or os.environ.get("USER", "?")
    try:
        if a.minutes == "off":
            was = disk_guard.clear_override(by)
            doc = {"override": None, "was_on": was}
        elif a.minutes is not None:
            mins = waits.parse_duration(a.minutes) / 60
            doc = {"override": disk_guard.set_override(mins, a.why or "", by)}
        else:
            doc = {"override": disk_guard.override_state()}
    except ValueError as err:
        print(json.dumps({"error": str(err)}) if a.json else f"override: {err}", file=sys.stdout if a.json else sys.stderr)
        return 2
    if a.json:
        print(json.dumps(doc))
    else:
        ov = doc["override"]
        print("override off" if ov is None else
              f"override ON until {time.strftime('%H:%M', time.localtime(ov['until']))} "
              f"({ov.get('left_min', round(ov['minutes']))} min): {ov['why']}. Heavy jobs go through; the disk floor holds.")
    return 0


# ---------------------------------------------------------------- reports
def picture() -> dict:
    cfg = disk_guard.config()
    return disk_guard.full(cfg, disk_guard.measure(cfg))


def cmd_mem(_a) -> int:
    m = picture()
    mem = m["mem"]
    print(f"swap {mem['swap_used_gb']} of {mem['swap_total_gb']} GB | pressure {mem['pressure_name']} | "
          f"{mem['free_pct']}% free | {mem['ram_gb']} GB RAM | disk {m['free_gb']} GB free")
    print(f"{'footprint':>10} {'in RAM':>8} {'procs':>6}  group")
    for key, g in sorted(mem["groups"].items(), key=lambda kv: -kv[1]["mem_gb"]):
        print(f"{g['mem_gb']:>7.1f} GB {g['rss_gb']:>5.1f} GB {g['count']:>6}  {machine.GROUPS[key]}")
    print("biggest other apps: " + ", ".join(f"{a['app']} {a['mem_gb']} GB" for a in mem["apps"]))
    print("footprint includes compressed and swapped memory; 'in RAM' (RSS) does not.")
    return 0


def cmd_sessions(_a) -> int:
    cfg = disk_guard.config()
    live = picture()["mem"]["sessions"]
    for s in live:
        state = "busy: render or build under it" if s["busy_render"] else "IDLE" if s["idle"] else "active"
        idle = "?" if s["idle_min"] is None else f"{s['idle_min']} min"
        print(f"{idle:>8} quiet  {s['mem_gb']:>5.2f} GB  {state:<7} {s['title']}  ({s['id']})")
    print(f"{len(live)} live, warning over {cfg['session_warn_over']}. Idle means no activity for "
          f"{cfg['session_idle_min']} min; a session can be waiting on a render in a Terminal tab, so look first.")
    return 0


verdict = machine.verdict


def cmd_orphans(_a) -> int:
    cfg = disk_guard.config()
    rows = picture()["mem"]["background"]
    spare = {c["pid"] for c in machine.unused(rows)}
    for c in rows:
        ports = ",".join(str(p) for p in c["ports"]) or "none"
        print(f"pid {c['pid']}  {c['label']}  [{c['where']}]  port {ports}  {c['mem_gb']} GB ({c['processes']} proc)  "
              f"up {c['age_h']} h, CPU {c['lifetime_cpu_pct']}% over its life")
        print(f"    {c['owner']}{', parent gone' if c['lost_parent'] else ''}  ->  {verdict(c, spare)}")
    total = sum(c["mem_gb"] for c in rows if c["pid"] in spare)
    print(f"\n{len(rows)} background trees. Unused: {len(spare)}, {total:.2f} GB. Approved stop kinds: "
          f"{', '.join(cfg['approved_stop_kinds']) or 'none (notify only)'}. Nothing was stopped.")
    return 0


def cmd_stop(a) -> int:
    cfg = disk_guard.config()
    if a.kind not in machine.STOP_KINDS:
        print(f"unknown kind '{a.kind}'. Known: {', '.join(machine.STOP_KINDS)}", file=sys.stderr)
        return 2
    rows = picture()["mem"]["background"]
    hit = [c for c in rows if c["kind"] == a.kind]
    for c in hit:
        print(f"pid {c['pid']}  {c['label']}  [{c['where']}]  {c['mem_gb']} GB  {c['owner']}")
    print(f"{a.kind}: {machine.STOP_KINDS[a.kind]}. {len(hit)} match now, {sum(c['mem_gb'] for c in hit):.2f} GB.")
    if not a.run:
        print("Dry run, nothing stopped.")
        return 0
    try:
        n = machine.stop(rows, a.kind, cfg, log=disk_guard.log)
    except PermissionError as err:
        print(f"refused: {err} in {disk_guard.CONFIG}. Only Rik's yes adds a kind.", file=sys.stderr)
        return 3
    print(f"asked {n} process(es) to quit")
    return 0


def stop_pid(pid: int, cfg: dict, rows: list[dict], log=print) -> dict:
    """Rik's click on one Stop button: SIGTERM one background tree (dev server, Studio or headless browser) by its root
    pid. It needs no approved_stop_kinds entry, but it goes through every re-check machine.stop does."""
    row = next((c for c in rows if c["pid"] == pid), None)
    if row is None:
        return {"stopped": 0, "refused": f"pid {pid} is not a dev server, Studio or headless browser tree in the current "
                                         "snapshot"}
    if row["protected"]:
        return {"stopped": 0, "refused": f"protected, never stopped ({row['protected']})"}
    if row["connected"]:
        return {"stopped": 0, "refused": "something is connected to it"}
    n, why = machine.stop_row(row, cfg, log, "stop-pid")
    return {"stopped": n, "refused": why}


def cmd_stop_pid(a) -> int:
    try:
        cfg = disk_guard.config()
        rows = picture()["mem"].get("background")
        if rows is None:
            raise RuntimeError("could not list processes")
        res = stop_pid(a.pid, cfg, rows, log=disk_guard.log_file)
        disk_guard.log_file(f"stop-pid {a.pid} (the app's Stop button): stopped {res['stopped']}"
                            + (f", refused: {res['refused']}" if res["refused"] else ""))
    except Exception as err:
        print(json.dumps({"error": f"{type(err).__name__}: {err}"}))
        return 1
    if a.json:
        print(json.dumps(res))
    else:
        print(f"asked {res['stopped']} process(es) to quit" if not res["refused"] else f"refused: {res['refused']}")
    return 0


# ---------------------------------------------------------------- PreToolUse hook
# Only the program at the start of a command counts. `grep ffmpeg`, `cat render.sh`, `git log -- render_queue.sh`,
# `echo "next dev"` and the text of a heredoc must never be refused.
HEREDOC = re.compile(r"(?<!<)<<(?!<)-?\s*\\?[\"']?([A-Za-z_]\w*)")
ASSIGN = re.compile(r"^[A-Za-z_]\w*=")
KEYWORDS = {"if", "then", "elif", "else", "do", "while", "until", "!", "{", "}"}
WRAPPERS = {"sudo", "time", "nohup", "exec", "command", "builtin", "nice", "caffeinate", "env", "timeout", "gtimeout",
            "stdbuf", "xargs", "arch"}
WRAPPER_ARG_FLAGS = {"-w", "-t", "-n", "-u", "-I", "-P", "-L", "-k", "-s"}
PACKAGE_ARG_FLAGS = {"--prefix", "-C", "--filter", "-F", "--cwd", "-w", "--workspace", "--dir", "-p", "--package"}
OUR_RENDERS = {"render_talkinghead", "make_reel", "batch_render", "render_batch", "render_slot"}
FFMPEG_INFO = {"-version", "-h", "-help", "--help", "-encoders", "-decoders", "-filters", "-formats", "-codecs",
               "-hwaccels", "-muxers", "-demuxers", "-pix_fmts", "-bsfs", "-protocols"}


def flatten(command: str) -> str:
    """Drops heredoc bodies and comments, and turns line breaks outside quotes into ';'."""
    kept, waiting = [], []
    for line in command.split("\n"):
        if waiting:
            if line.strip() == waiting[0]:
                waiting.pop(0)
            continue
        kept.append(line)
        waiting = HEREDOC.findall(line)
    text, out, quote, i = "\n".join(kept), [], "", 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'" and i + 1 < len(text):
            out.append(" " if text[i + 1] == "\n" else text[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1] in " \t\n;&|("):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif ch == "\n":
            ch = " ; "
        out.append(ch)
        i += 1
    return "".join(out)


def segments(command: str) -> list[list[str]]:
    lex = shlex.shlex(flatten(command), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    out, cur = [], []
    for tok in lex:
        if tok and set(tok) <= set(";&|()"):
            out.append(cur)
            cur = []
        else:
            cur.append(tok)
    out.append(cur)
    return [s for s in out if s]


def after_flags(args: list[str], with_arg: set[str]) -> list[str]:
    """args from the first word that is not a flag (or a flag's value)."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in with_arg else 1
    return args[i:]


def words(args: list[str]) -> list[str]:
    return [a for a in args if not a.startswith("-")]


def judge(tokens: list[str], depth: int = 0) -> tuple[str, str] | None:
    """('heavy'|'server', program name) for one simple command, or None."""
    t = list(tokens)
    while t:
        if t[0] in KEYWORDS or ASSIGN.match(t[0]):
            t.pop(0)
        elif os.path.basename(t[0]) in WRAPPERS:
            wrapper = os.path.basename(t.pop(0))
            t = after_flags(t, WRAPPER_ARG_FLAGS)
            if wrapper in ("timeout", "gtimeout") and t and re.match(r"^\d+(\.\d+)?[smhd]?$", t[0]):
                t.pop(0)
        else:
            break
    if not t or depth > 3:
        return None
    path, args = t[0], t[1:]
    prog = os.path.basename(path)
    if prog in ("bash", "sh", "zsh"):
        for i, arg in enumerate(args):
            if not arg.startswith("-"):
                return judge(args[i:], depth + 1)
            if arg == "-n":                                      # syntax check only
                return None
            if "c" in arg and not arg.startswith("--") and i + 1 < len(args):
                return heavy_command(args[i + 1], depth + 1)
        return None
    if re.match(r"^[Pp]ython(\d(\.\d+)?)?$", prog):
        rest = args
        while rest and rest[0].startswith("-"):
            if rest[0] in ("-c", "-"):
                return None
            if rest[0] == "-m":
                return judge(rest[1:], depth + 1)
            rest = rest[1:]
        return judge(rest, depth + 1) if rest else None
    if prog in ("npx", "bunx"):
        return judge(after_flags(args, PACKAGE_ARG_FLAGS), depth + 1)
    if prog in ("npm", "pnpm", "yarn", "bun"):
        rest = after_flags(args, PACKAGE_ARG_FLAGS)
        if not rest:
            return None
        if rest[0] in ("exec", "dlx", "x"):
            return judge(after_flags(rest[1:], PACKAGE_ARG_FLAGS), depth + 1)
        if rest[0] == "run":
            rest = after_flags(rest[1:], PACKAGE_ARG_FLAGS)
        if not rest:
            return None
        script = rest[0]
        if script == "tauri":
            return judge(rest, depth + 1)
        if re.match(r"^(dev|preview|studio)(:.*)?$", script):
            return "server", f"{prog} {script}"
        if re.match(r"^(build|render)(:.*)?$", script):
            return "heavy", f"{prog} {script}"
        if prog == "bun" and re.search(r"\.[cm]?[jt]s$", script):
            return judge(rest, depth + 1)
        if prog in ("bun", "pnpm", "yarn"):                      # `pnpm next dev`, `yarn remotion render`
            return judge(rest, depth + 1)
        return None
    if prog == "node":
        rest = after_flags(args, {"-r", "--require", "--import", "--loader"})
        if not rest or {"-e", "-p", "--eval", "--check"} & set(args):
            return None
        for tool in ("hyperframes", "remotion"):
            if f"/{tool}" in rest[0] or f"@{tool}/" in rest[0]:
                return judge([tool, *rest[1:]], depth + 1)
        return judge(rest, depth + 1)

    name = re.sub(r"\.(sh|py|mjs|cjs|js|ts)$", "", re.sub(r"(?<=.)@[\w.^~-]+$", "", prog))
    if {"--help", "--version"} & set(args):
        return None
    sub = (words(args) or [""])[0]
    if name == "ffmpeg":
        if not args or FFMPEG_INFO & set(args) or "-vn" in args:
            return None
        pairs = set(zip(args, args[1:]))
        light = {("-frames:v", "1"), ("-vframes", "1"), ("-c", "copy"), ("-codec", "copy"), ("-c:v", "copy"),
                 ("-vcodec", "copy")}
        return None if pairs & light else ("heavy", "ffmpeg")
    if name in OUR_RENDERS:
        return "heavy", name
    if name == "render_queue":
        if sub not in ("run", "hold") or "--class=remote" in args or ("--class", "remote") in set(zip(args, args[1:])):
            return None
        return "heavy", f"render_queue {sub}"
    if name == "remotion":
        kinds = {"render": "heavy", "still": "heavy", "benchmark": "heavy", "studio": "server", "preview": "server"}
    elif name == "hyperframes":
        kinds = {"render": "heavy", "snapshot": "heavy", "preview": "server", "studio": "server"}
    elif name == "next":
        kinds = {"build": "heavy", "dev": "server", "start": "server", "": "server"}
    elif name == "vite":
        kinds = {"build": "heavy", "dev": "server", "preview": "server", "serve": "server", "": "server"}
    elif name == "astro":
        kinds = {"build": "heavy", "dev": "server", "preview": "server"}
    elif name == "wrangler":
        if words(args)[:2] == ["pages", "dev"]:
            return "server", "wrangler pages dev"
        kinds = {"dev": "server"}
    elif name == "swift":
        kinds = {"build": "heavy", "test": "heavy"}
    elif name == "cargo":
        if words(args)[:1] == ["tauri"]:
            return judge(["tauri", *args[args.index("tauri") + 1:]], depth + 1)
        kinds = {c: "heavy" for c in ("build", "test", "run", "check", "clippy")}
    elif name == "tauri":
        kinds = {"dev": "heavy", "build": "heavy"}
    elif name == "xcodebuild":
        info = {"-version", "-list", "-showBuildSettings", "-showsdks", "-showdestinations", "-help", "clean"}
        return None if info & set(args) else ("heavy", "xcodebuild")
    else:
        return None
    return (kinds[sub], f"{name} {sub}".strip()) if sub in kinds else None


def heavy_command(command: str, depth: int = 0) -> tuple[str, str] | None:
    """The first heavy job or server start in a whole shell line."""
    for seg in segments(command):
        hit = judge(seg, depth)          # `guard.py heavy ... -- cmd` is not matched: it checks memory itself
        if hit:
            return hit
    return None


def cmd_hook(_a) -> int:
    """Fails open: a broken guard must never stop all work."""
    try:
        event = json.load(sys.stdin)
        tool, data = event.get("tool_name", ""), event.get("tool_input") or {}
        if tool.endswith("preview_start"):
            hit = ("server", "preview_start") if data.get("name") else None
        elif tool == "Bash" or tool.endswith("run_in_terminal"):
            command = data.get("command") or ""
            hit = heavy_command(command)
        else:
            hit = None
        if not hit:
            return 0
        why, m = admission()
        if not why:
            return 0
        kind, name = hit
        what = "server start" if kind == "server" else "heavy job"
        try:                                  # every refusal is counted, for the next calibration (27 Nov 2026)
            waits.event({"event": "hook refused", "label": name, "why": why,
                         "session": os.environ.get("CLAUDE_CODE_HOST_SESSION_ID")})
        except Exception:
            pass
        print(f"Machine guard, {what} ({name}) not started. {refusal(why, m)} Do not retry in a loop: tell Rik, or "
              "start `guard.py wait-for heavy` once with run_in_background and end the turn (it wakes you when heavy "
              "jobs are admitted again). Only Rik turns on the override (Disk Doctor, or `guard.py override 30m --why "
              "\"<his words>\"`).", file=sys.stderr)
        return 2
    except Exception as err:
        print(f"machine guard hook skipped: {type(err).__name__}", file=sys.stderr)
        return 0


def main() -> int:
    argv, command = split_command(sys.argv[1:])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("can-start")
    c.add_argument("what", choices=["heavy", "server"])
    c.add_argument("--quick", action="store_true")
    c.set_defaults(fn=cmd_can_start)
    h = sub.add_parser("heavy")
    h.add_argument("label")
    h.add_argument("--no-wait", action="store_true")
    h.add_argument("--wait-memory", type=int, default=0)
    h.set_defaults(fn=cmd_heavy)
    d = sub.add_parser("admit")
    d.add_argument("--wait-memory", type=int, default=0)
    d.set_defaults(fn=cmd_admit)
    sub.add_parser("mem").set_defaults(fn=cmd_mem)
    sub.add_parser("sessions").set_defaults(fn=cmd_sessions)
    sub.add_parser("orphans").set_defaults(fn=cmd_orphans)
    s = sub.add_parser("stop")
    s.add_argument("kind")
    s.add_argument("--run", action="store_true")
    s.set_defaults(fn=cmd_stop)
    sp = sub.add_parser("stop-pid")
    sp.add_argument("pid", type=int)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_stop_pid)
    sub.add_parser("hook").set_defaults(fn=cmd_hook)
    w = sub.add_parser("wait-for")
    w.add_argument("kind", choices=["job", "file", "mount", "heavy", "pid"])
    w.add_argument("target", nargs="?")
    w.add_argument("--until", choices=["start", "done", "gone"])
    w.add_argument("--timeout", default="12h")
    w.add_argument("--stable", default="")
    w.set_defaults(fn=cmd_wait_for)
    o = sub.add_parser("override")
    o.add_argument("minutes", nargs="?")
    o.add_argument("--why", default="")
    o.add_argument("--json", action="store_true")
    o.add_argument("--by", default="", help="who switched it (the app passes 'Rik in Disk Doctor')")
    o.set_defaults(fn=cmd_override)
    a = ap.parse_args(argv)
    a.command = command
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
