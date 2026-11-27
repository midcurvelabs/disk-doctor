"""Storage lifecycle tiers for rik-media (27 Nov 2026). Policy text: docs/2026-11-27-storage-policy.md.

Two tiers, each off until Rik adds its id to config.json "approved_tiers":

  media-work    a project's work/ (or _work/) folder, once its final/ holds a file and nothing in work/ changed for
                `media_work_after_days` (3). Intermediates of a delivered cut.
  old-renders   superseded render versions: in <project>/renders/, files grouped by the name before _v<N>; all but the
                highest version go, only when final/ holds a file, the file is 20 MB or more, not hardlinked (link
                count 1: a hardlink into final/ or an upload folder frees nothing), and unchanged for
                `render_after_hours` (24). Same rule as storage-cleanup/prune_renders.sh (23 Nov), now in the guard,
                with the Desk check added.

Never, in either tier: final/, source/, takes, anything under a symlink (rik-media/GodModePod is the SanDisk), anything a
Desk round created in the last `desk_live_days` (30) shows or a round without feedback shows, a path with an open file,
and the hard protections in tiers.refusal.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

HOME = Path.home()
MEDIA = Path(os.environ.get("RIK_MEDIA", HOME / "Documents/rik-media"))
DESK_DATA = Path(os.environ.get("CLIP_DESK_DATA", HOME / "Documents/rik-docs/02_projects/RikGPT/shorts/_system/desk"))
VERSION = re.compile(r"^(.+)_v(\d+)([._].*)?$")
MB = 1024 ** 2


def cfg_value(key: str, default):
    try:
        import disk_guard
        return disk_guard.config().get(key, default)
    except Exception:
        return default


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def desk_live(days: float | None = None) -> set[str]:
    """Real paths of rik-media files and folders that a live Desk round shows: rounds created in the last `days`, and
    any round with no feedback file yet. Strings in a round are paths relative to rik-media (render, video, poster,
    mediaBase), sometimes /media/<rel> URLs or absolute paths."""
    days = cfg_value("desk_live_days", 30) if days is None else days
    rounds, fb = DESK_DATA / "rounds", DESK_DATA / "feedback"
    out: set[str] = set()
    if not rounds.is_dir():
        return out
    cutoff = time.time() - days * 86400
    for f in rounds.glob("*.json"):
        try:
            if f.stat().st_mtime < cutoff and (fb / f.name).exists():
                continue
            doc = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        for s in _strings(doc):
            if "/" not in s or len(s) > 400 or "\n" in s:
                continue
            rel = s.split("?")[0].split("#")[0]
            if rel.startswith("/media/"):
                rel = rel[len("/media/"):]
            p = Path(rel) if rel.startswith("/") else MEDIA / rel
            try:
                if p.exists():
                    out.add(os.path.realpath(p))
            except (OSError, ValueError):          # prose with slashes, not a path
                pass
    return out


def shown(real: str, live: set[str]) -> str | None:
    """Why a path must stay because a live Desk round shows it, or something inside it, or it sits inside a shown folder."""
    for q in live:
        if q == real or q.startswith(real + "/") or real.startswith(q + "/"):
            return f"a live Desk round shows {q.replace(str(HOME), '~')}"
    return None


def has_final(project: Path) -> bool:
    try:
        return any(e.is_file() for e in os.scandir(project / "final"))
    except OSError:
        return False


def newest_mtime(d: Path) -> float:
    newest = 0.0
    for root, dirs, files in os.walk(d):
        for name in files + dirs:
            try:
                newest = max(newest, os.lstat(os.path.join(root, name)).st_mtime)
            except OSError:
                pass
    return newest


def tree_bytes(d: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(d):
        for name in files:
            try:
                st = os.lstat(os.path.join(root, name))
                if st.st_nlink == 1:
                    total += st.st_blocks * 512
            except OSError:
                pass
    return total


def project_dirs(name: str) -> list[Path]:
    """Folders named `name` two to four levels under rik-media, never through a symlink."""
    out = []
    for root, dirs, _files in os.walk(MEDIA):
        depth = len(Path(root).relative_to(MEDIA).parts)
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d)) and not d.startswith(".")]
        if depth >= 4:
            dirs[:] = []
        for d in list(dirs):
            if d == name and depth >= 1:
                out.append(Path(root) / d)
                dirs.remove(d)
            elif d in ("final", "source", "takes", "raw"):
                dirs.remove(d)
    return out


def t_media_work(entry) -> list[dict]:
    after = cfg_value("media_work_after_days", 3) * 86400
    live, now, out = desk_live(), time.time(), []
    for work in sorted(project_dirs("work") + project_dirs("_work")):
        project = work.parent
        label = str(work).replace(str(MEDIA) + "/", "")
        if not has_final(project):
            continue                                    # not delivered: no entry, it is not a candidate at all
        real = os.path.realpath(work)
        import tiers
        why = tiers.refusal(work, derived=True) or shown(real, live)   # e.g. a HyperFrames project (.hyperframes) inside
        age = now - newest_mtime(work)
        if why is None and age < after:
            why = f"changed {age / 86400:.1f} days ago (waits {after / 86400:g})"
        size = tree_bytes(work)
        if size < 50 * MB:
            continue
        e = entry(label, [] if why else [work], skip=why, id="media-work")
        e["bytes"] = size if not why else 0
        e["held_bytes"] = size if why else 0
        out.append(e)
    return out


def delete_victims(rows: list[dict], log=print) -> None:
    """Run mode of old-renders: each listed file once more through the hard protections and the open-file check."""
    import tiers
    files = [p for e in rows if not e["skip"] for p in e["paths"]]
    if not files:
        return
    held = tiers.Held(tiers.open_files(), tiers.held_prefixes(MEDIA))
    for p in files:
        real = os.path.realpath(p)
        why = tiers.refusal(p) or held.who(real) or (None if p.is_file() and not p.is_symlink() else "not a plain file")
        if why:
            log(f"old-renders: kept {p} ({why})")
            continue
        try:
            p.unlink()
        except OSError as err:
            log(f"old-renders: could not remove {p}: {err}")


def t_old_renders(entry) -> list[dict]:
    after = cfg_value("render_after_hours", 24) * 3600
    live, now, out = desk_live(), time.time(), []
    for renders in sorted(project_dirs("renders")):
        project = renders.parent
        if not has_final(project):
            continue
        groups: dict[str, list[tuple[int, Path]]] = {}
        try:
            files = [Path(e.path) for e in os.scandir(renders) if e.is_file(follow_symlinks=False)]
        except OSError:
            continue
        for f in files:
            m = VERSION.match(f.name)
            if m:
                groups.setdefault(m.group(1), []).append((int(m.group(2)), f))
        victims, held, why_held = [], 0, None
        for rows in groups.values():
            top = max(v for v, _f in rows)
            for v, f in rows:
                if v == top:
                    continue
                try:
                    st = f.lstat()
                except OSError:
                    continue
                if st.st_nlink > 1 or st.st_size < 20 * MB:
                    continue
                why = shown(os.path.realpath(f), live)
                if why is None and now - st.st_mtime < after:
                    why = f"newer than {after / 3600:g} h"
                if why:
                    held += st.st_size
                    why_held = why
                    continue
                victims.append(f)
        label = str(project).replace(str(MEDIA) + "/", "")
        if victims:
            e = entry(f"{label} ({len(victims)} old versions)", victims, id="old-renders")
            out.append(e)
        if held:
            e = entry(f"{label}: older versions kept", skip=why_held, id="old-renders")
            e["held_bytes"] = held
            out.append(e)
    return out
