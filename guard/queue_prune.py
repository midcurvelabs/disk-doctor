"""The render queue's two cleanups, moved here from clip-desk/render_queue.sh (`prune_work`, `sweep_tmp`) on 26 Nov 2026 so
the guard holds the only delete logic. Same age rules and the same stderr lines as the bash they replace; on top of
them the in-use check (one lsof, only when something is a candidate) and the hard protections of tiers.refusal.

  work and _work, one level under RENDER_QUEUE_PRUNE_ROOT (default rik-media/RikGPT/shorts): removed when no regular file
  in them changed in RENDER_QUEUE_PRUNE_HOURS (24). A symlinked work folder is never touched.
  plates-spec-* in $TMPDIR: removed when nothing in them (the folder included) changed in RENDER_QUEUE_TMP_HOURS (24).

Deletes happen only inside the resolved prune root and the resolved $TMPDIR. The prune root may be a symlink or a
folder on the SanDisk, so it is resolved first and everything is judged against the resolved path.
"""
from __future__ import annotations

import glob
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import tiers


def hours(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def fresh_file(d: str, cutoff: float) -> bool:
    """True when a regular file inside d changed after cutoff (find -type f -mmin; symlinks are not followed)."""
    for root, _dirs, files in os.walk(d):
        for f in files:
            try:
                st = os.lstat(os.path.join(root, f))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode) and st.st_mtime > cutoff:
                return True
    return False


def fresh_any(d: str, cutoff: float) -> bool:
    """True when d or anything in it, of any kind, changed after cutoff (find d -mmin, which includes d itself)."""
    for root, dirs, files in os.walk(d):
        for n in [root, *(os.path.join(root, x) for x in dirs + files)]:
            try:
                if os.lstat(n).st_mtime > cutoff:
                    return True
            except OSError:
                continue
    return False


def human(d: str) -> str:
    """What `du -sh d | cut -f1` printed."""
    r = subprocess.run(["/usr/bin/du", "-sh", d], capture_output=True, text=True, errors="replace")
    return r.stdout.split("\t")[0].strip()


def run(tmp_only: bool = False) -> int:
    err = sys.stderr
    prune_root = os.environ.get("RENDER_QUEUE_PRUNE_ROOT") or str(Path.home() / "Documents/rik-media/RikGPT/shorts")
    tmp = os.environ.get("TMPDIR") or "/tmp"
    now = time.time()
    work_cut = now - hours("RENDER_QUEUE_PRUNE_HOURS", 24) * 3600
    tmp_cut = now - hours("RENDER_QUEUE_TMP_HOURS", 24) * 3600
    roots = [prune_root, tmp]
    work, plates = [], []
    if not tmp_only and os.path.isdir(prune_root):
        for d in sorted(glob.glob(os.path.join(prune_root, "*", "work"))) + sorted(
                glob.glob(os.path.join(prune_root, "*", "_work"))):
            if os.path.isdir(d) and not os.path.islink(d) and not fresh_file(d, work_cut):
                work.append(d)
    if os.path.isdir(tmp):
        for d in sorted(glob.glob(os.path.join(tmp.rstrip("/"), "plates-spec-*"))):
            if os.path.isdir(d) and not os.path.islink(d) and not fresh_any(d, tmp_cut):
                plates.append(d)
    if not (work or plates):
        return 0
    tiers.clear_caches()
    held = tiers.Held(tiers.open_files(), tiers.held_prefixes(*roots))       # the only lsof, and only now

    def allowed(d: str) -> bool:
        why = tiers.refusal(d, roots=roots) or held.who(os.path.realpath(d))
        if why:
            print(f"render_queue: left {d} alone, {why}", file=err)
        return not why

    def drop(d: str) -> bool:
        try:
            shutil.rmtree(d)
            return True
        except OSError as e:
            print(f"render_queue: could not remove {d}: {e}", file=err)
            return False

    for d in work:
        if allowed(d):
            print(f"render_queue: pruned stale cache {d} ({human(d)})", file=err)
            drop(d)
    n = sum(1 for d in plates if allowed(d) and drop(d))
    if n:
        print(f"render_queue: swept {n} stale engine temp folders from $TMPDIR", file=err)
    return 0
