"""Cleanup tiers for disk_guard.py. Every tier can list exactly what it would delete; nothing runs unless the tier id is
in config.json "approved_tiers" (Rik's yes).

Adapted from rik-code/projects/storage-cleanup/tier1.sh (29 Oct 2026), split so each group can be approved on its own.
Left out on purpose, although tier1.sh deletes them:
  ~/.cache/hyperframes/history   HyperFrames' per-project version history (Studio undo), not a render cache
  <project>/.hyperframes         holds the history-id that links a project to that history, plus video-state.json
  installers in ~/Downloads      Rik's downloads, not a cache
The two script tiers call the existing tools (prune_renders.sh, deliver_cleanup.py) so their own safety rules apply.
"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

HOME = Path.home()
CODE = HOME / "Documents/rik-code"
STORAGE = CODE / "projects/storage-cleanup"
DESK = CODE / "projects/clip-desk"
ENGINE = CODE / "projects/video-engine/shorts"
DAY = 86400


def user_tmp() -> Path:
    t = os.environ.get("TMPDIR")
    if not t:
        t = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True).stdout.strip()
    return Path(t or "/private/tmp")


def running(pattern: str) -> bool:
    """A process whose full command line matches the regex (case-insensitive)."""
    return subprocess.run(["pgrep", "-if", pattern], capture_output=True).returncode == 0


def app_open(name: str) -> bool:
    return subprocess.run(["pgrep", "-x", name], capture_output=True).returncode == 0


def commands() -> str:
    return subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True, errors="replace").stdout


def open_files() -> list[tuple[str, str, str]] | None:
    """(command, fd, path) for every file and working directory this user's processes hold. None if lsof told nothing."""
    try:
        out = subprocess.run(["/usr/sbin/lsof", "-w", "-u", str(os.getuid()), "-Fcfn"], capture_output=True, text=True,
                             errors="replace", timeout=180).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    rows, cmd, fd = [], "", ""
    for line in out.splitlines():
        tag, val = line[:1], line[1:]
        if tag == "c":
            cmd = val
        elif tag == "f":
            fd = val
        elif tag == "n" and val.startswith("/"):
            rows.append((cmd, fd, val))
    return rows or None


def inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder + "/")


def node_project_user(d: Path, uses) -> str | None:
    """Why a .next folder must stay: a Node process works in its project. A running next-server does not show the
    project path in its command line, so the working directory is the only reliable sign (26 Nov 2026)."""
    if uses is None:
        return "could not check open files"
    projects = CODE / "projects"
    top = projects / d.relative_to(projects).parts[0] if projects in d.parents else d.parent
    folder = os.path.realpath(top)
    hit = next((c for c, fd, n in uses if fd == "cwd" and c.startswith(("node", "next", "bun")) and inside(n, folder)),
               None)
    return f"{hit} is running from {top.name}" if hit else None


def size(p: Path) -> int:
    """Bytes on disk, symlinks not followed."""
    try:
        if p.is_symlink() or p.is_file():
            return p.lstat().st_blocks * 512
    except OSError:
        return 0
    total = 0
    for root, _dirs, files in os.walk(p):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_blocks * 512
            except OSError:
                pass
    return total


def older(p: Path, seconds: float) -> bool:
    try:
        return time.time() - p.lstat().st_mtime > seconds
    except OSError:
        return False


def entry(label, paths=(), cmd=None, measure=None, skip=None, note=None, pre=None, ignore_open=()):
    """One line of a tier. paths are deleted directly; cmd is a tool's own clean command measured on `measure`.
    pre is a command run just before the paths are deleted; ignore_open names processes whose open files there do not
    block the delete (the owner that pre stops)."""
    paths = [Path(p) for p in paths if Path(p).exists() and not Path(p).is_symlink()]
    sized = paths if cmd is None else [Path(m) for m in ([measure] if measure else []) if Path(m).exists()]
    return {"label": label, "paths": paths, "cmd": cmd, "bytes": 0 if skip else sum(size(p) for p in sized),
            "measured": [str(p) for p in sized], "skip": skip, "note": note, "pre": pre,
            "ignore_open": tuple(ignore_open)}


# ---------------------------------------------------------------- engine scratch
def t_engine():
    out = []
    busy_engine = running(r"render_talkinghead|remotion (render|bundle)|video-engine.*render")
    out.append(entry("Remotion bundle caches in video-engine",
                     [ENGINE / "video-editor/.bundle-cache", ENGINE / "video-editor/.geom-bundle-cache"],
                     skip="a video-engine render is running" if busy_engine else None))
    tmp = user_tmp()
    out.append(entry("Remotion temp bundles older than 1 day",
                     [p for p in tmp.glob("remotion-webpack-bundle-*") if older(p, DAY)]))
    hfx = tmp / f"hyperframes-extract-cache-{os.getuid()}"
    busy_hf = running(r"hyperframes(@[0-9.]+)? (check|render|preview)|batch_render")
    frames = [p for p in hfx.glob("hfcache-*") if older(p, DAY)] if busy_hf else [hfx]
    out.append(entry("HyperFrames frame cache" + (", older than 1 day (HyperFrames is running)" if busy_hf else ""),
                     frames))
    nexts, kept, uses = [], [], open_files()
    for root, dirs, _files in os.walk(CODE):
        if ".next" in dirs:
            d = Path(root) / ".next"
            if older(d, 2 * DAY):
                why = node_project_user(d, uses)
                if why:
                    kept.append(why)
                else:
                    nexts.append(d)
        dirs[:] = [x for x in dirs if x not in ("node_modules", ".git", ".next", "target")]
    out.append(entry("Next.js .next build folders untouched 2+ days", nexts))
    if kept:
        out.append(entry(".next build folders in use", skip="; ".join(sorted(set(kept)))))
    pal = HOME / "Library/Caches/PalmierPro"
    if running("palmier"):
        out.append(entry("Palmier image videos older than 1 day (Palmier is open)",
                         [f for f in (pal / "ImageVideos").rglob("*") if f.is_file() and older(f, DAY)]))
    else:
        out.append(entry("Palmier ImageVideos + MediaVisualCache", [pal / "ImageVideos", pal / "MediaVisualCache"]))
    return out


# ---------------------------------------------------------------- package caches
def t_packages():
    out = []
    out.append(entry("npm download cache (_cacache)", cmd=["npm", "cache", "clean", "--force"],
                     measure=HOME / ".npm/_cacache"))
    cmds = commands()
    npx = HOME / ".npm/_npx"
    idle = [p for p in npx.glob("*") if older(p, 2 * DAY) and p.name not in cmds] if npx.is_dir() else []
    out.append(entry("npx installs untouched 2+ days and not running", idle))
    out.append(entry("pnpm store, unreferenced packages only", cmd=["pnpm", "store", "prune"],
                     measure=HOME / "Library/pnpm/store", note="upper bound: size of the whole store, prune frees less"))
    out.append(entry("uv cache", cmd=["uv", "cache", "clean"], measure=HOME / ".cache/uv"))
    out.append(entry("pip cache", cmd=["pip3", "cache", "purge"], measure=HOME / "Library/Caches/pip"))
    out.append(entry("bun cache", cmd=["bun", "pm", "cache", "rm"], measure=HOME / ".bun/install/cache"))
    out.append(entry("cargo registry cache + node-gyp headers",
                     [HOME / ".cargo/registry/cache", HOME / "Library/Caches/node-gyp"]))
    return out


# ---------------------------------------------------------------- Xcode and native build output
def t_xcode():
    busy = "Xcode or xcodebuild is running" if (app_open("Xcode") or app_open("xcodebuild")) else None
    tmp_builds = [p for p in Path("/private/tmp").glob("*-derived*") if p.is_dir() and older(p, 6 * 3600)]
    dd = HOME / "Library/Developer/Xcode/DerivedData"
    return [
        entry("Xcode DerivedData untouched 2+ days", [p for p in dd.glob("*") if p.is_dir() and older(p, 2 * DAY)],
              skip=busy),
        entry("/private/tmp *-derived* build folders older than 6 hours", tmp_builds, skip=busy),
        entry("disk-doctor Rust target + noop SwiftPM .build",
              [CODE / "projects/disk-doctor/src-tauri/target", *CODE.glob("projects/noop/Packages/*/.build")]),
    ]


# ---------------------------------------------------------------- app caches (only while the app is closed)
def t_apps():
    return [
        entry("Chrome web cache (~/Library/Caches/Google)", [HOME / "Library/Caches/Google"],
              skip="Chrome is open" if app_open("Google Chrome") else None),
        entry("Dia web cache", [HOME / "Library/Caches/Dia", HOME / "Library/Caches/company.thebrowser.dia"],
              skip="Dia is open (quit it to free this)" if app_open("Dia") else None),
        entry("Codex temp + cache", [HOME / ".codex/.tmp", HOME / ".codex/cache"],
              skip="Codex is running" if (app_open("Codex") or running("codex exec")) else None),
    ]


# ---------------------------------------------------------------- iCloud Drive download cache (Rik's yes, 26 Nov 2026)
BIRD = HOME / "Library/Caches/CloudKit/com.apple.bird"
ICLOUD_MIN = 2 * 1024 ** 3


def icloud_synced() -> str | None:
    """None when every iCloud Drive container is caught up, else why not. Nothing waits to upload then, so the cache
    holds only copies of files that live on Apple's servers."""
    try:
        out = subprocess.run(["brctl", "status"], capture_output=True, text=True, errors="replace", timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return "could not read brctl status"
    rows = [l for l in out.splitlines() if l.startswith("<")]
    if not rows:
        return "brctl status listed no iCloud Drive containers"
    behind = [l for l in rows if "caught-up" not in l]
    return f"{len(behind)} iCloud Drive container(s) still syncing" if behind else None


def t_icloud():
    """bird (iCloud Drive) keeps downloaded and uploaded chunks in Assets and MMCS and never trims them: 30 GB on
    26 Nov 2026 while iCloud Drive held 54 MB of real files. Stop bird (launchd starts it again), then delete."""
    paths = [p for d in BIRD.glob("*") if d.is_dir() for p in (d / "Assets", d / "MMCS") if p.is_dir()]
    total = sum(size(p) for p in paths)
    if not paths or total < ICLOUD_MIN:
        return [entry("iCloud Drive download cache under 2 GB", skip="small, left alone")]
    return [entry("iCloud Drive download cache (bird Assets + MMCS)", paths, skip=icloud_synced(),
                  pre=["/usr/bin/killall", "bird"], ignore_open=("bird",),
                  note="copies of iCloud Drive files; they download again when opened")]


# ---------------------------------------------------------------- old render versions (not rebuildable cheaply)
def t_old_renders(run=False):
    r = subprocess.run(["/bin/bash", str(STORAGE / "prune_renders.sh"), *(["--run"] if run else [])],
                       capture_output=True, text=True, timeout=600)
    out, cur = [], None
    for line in r.stdout.splitlines():
        m = re.match(r"\s+([0-9.]+) GB\s+(\S.*?) \((\d+) old versions\)$", line)
        if m:
            cur = {"label": f"{m.group(2)} ({m.group(3)} old versions)", "paths": [], "cmd": None,
                   "bytes": int(float(m.group(1)) * 1024 ** 3), "measured": [], "skip": None, "note": None}
            out.append(cur)
        elif cur and line.strip().startswith("- "):
            cur["measured"].append(line.strip()[2:])
    if r.returncode:
        out.append(entry("prune_renders.sh", skip=f"failed rc {r.returncode}: {r.stderr.strip()[:200]}"))
    return out


# ---------------------------------------------------------------- delivered shorts (deliver_cleanup.py)
def t_delivered(run=False):
    ready = sorted(p.name[:-len(".ready")] for p in (ENGINE / "video-editor/studio/_delivered").glob("*.ready"))
    if not ready:
        return []
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    r = subprocess.run(["/usr/local/bin/python3", str(DESK / "deliver_cleanup.py"), *ready,
                        *(["--apply"] if run else [])], capture_output=True, text=True, timeout=600, env=env)
    out, cur, blocked = [], None, 0
    for line in r.stdout.splitlines():
        m = re.match(r"(?:dry|apply)\s+(\S+): (?:would free|freed) ([0-9.]+) (GB|MB)", line)
        if m:
            n = float(m.group(2)) * (1e9 if m.group(3) == "GB" else 1e6)
            cur = {"label": m.group(1), "paths": [], "cmd": None, "bytes": int(n), "measured": [], "skip": None,
                   "note": None}
            out.append(cur)
        elif cur and line.strip().startswith("- "):
            cur["measured"].append(line.strip()[2:])
        elif line.startswith("skip"):
            blocked += 1
    if blocked:
        out.append(entry(f"{blocked} delivered short(s)", skip="deliver_cleanup.py refused (final reel not readable, "
                                                             "versions pending or regression set)"))
    if r.returncode:
        out.append(entry("deliver_cleanup.py", skip=f"failed rc {r.returncode}: {r.stderr.strip()[:200]}"))
    return out


TIERS = {
    "engine": ("Video engine scratch", "Rebuilds itself on the next render or check. No download.", t_engine),
    "packages": ("Package caches", "Downloads again on the next install, needs network.", t_packages),
    "xcode": ("Xcode and native build output", "Rebuilds on the next build (a clean build is slow).", t_xcode),
    "apps": ("App caches", "Web and app caches; each is skipped while its app is open.", t_apps),
    "icloud": ("iCloud Drive download cache", "Copies of iCloud Drive files, only while sync is caught up. They "
               "download again when opened.", t_icloud),
    "old-renders": ("Superseded render versions", "NOT rebuildable cheaply. prune_renders.sh: keeps the newest version "
                    "in projects that have a final.", t_old_renders),
    "delivered-shorts": ("Delivered shorts' cut files", "Regenerable from the take. deliver_cleanup.py moves the cut "
                         "key with the cut.", t_delivered),
}
SCRIPT_TIERS = ("old-renders", "delivered-shorts")


def plan(tier: str):
    """What the tier would delete now. A folder with an open file or a working directory inside it is left alone."""
    rows = TIERS[tier][2]()
    if tier in SCRIPT_TIERS or not any(e["paths"] and not e["skip"] for e in rows):
        return rows
    uses, extra = open_files(), []
    for e in rows:
        if e["skip"] or not e["paths"]:
            continue
        free = []
        for p in e["paths"]:
            real = os.path.realpath(p)
            who = "could not check open files" if uses is None else next(
                (f"{c} has it open" for c, _fd, n in uses if inside(n, real) and c not in e["ignore_open"]), None)
            if who:
                extra.append(entry(str(p).replace(str(HOME), "~"), skip=who))
            else:
                free.append(p)
        if len(free) != len(e["paths"]):
            e.update(paths=free, measured=[str(p) for p in free], bytes=sum(size(p) for p in free))
    return rows + extra


def _safe(p: Path) -> bool:
    s = str(p)
    if "/.cache/hyperframes/history" in s or s.rstrip("/") in (str(HOME), str(CODE), str(HOME / "Documents")):
        return False
    roots = [str(HOME) + "/", str(user_tmp()).rstrip("/") + "/"]
    return any(s.startswith(r) for r in roots) or fnmatch.fnmatch(s, "/private/tmp/*-derived*")


def apply(tier: str, log=print) -> None:
    """Delete what plan(tier) lists. Script tiers run their tool with its own apply flag."""
    if tier in SCRIPT_TIERS:
        for e in TIERS[tier][2](run=True):
            log(f"{tier}: {e['label']}" + (f" skipped: {e['skip']}" if e["skip"] else " done"))
        return
    for e in plan(tier):
        if e["skip"] or not (e["paths"] or (e["cmd"] and e["measured"])):
            continue
        if e["cmd"]:
            if shutil.which(e["cmd"][0]):
                r = subprocess.run(e["cmd"], capture_output=True, text=True, timeout=600)
                log(f"{tier}: {' '.join(e['cmd'])} rc {r.returncode}")
            continue
        if e.get("pre"):
            r = subprocess.run(e["pre"], capture_output=True, text=True, timeout=60)
            log(f"{tier}: {' '.join(e['pre'])} rc {r.returncode}")
        for p in e["paths"]:
            if not _safe(p) or p.is_symlink():
                log(f"{tier}: refused unsafe path {p}")
                continue
            try:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
            except OSError as err:
                log(f"{tier}: could not remove {p}: {err}")
        log(f"{tier}: removed {e['label']} ({len(e['paths'])} path(s))")
