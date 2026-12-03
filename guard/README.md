# Machine guard: disk, SanDisk and memory (26 Nov 2026)

On this 16 GB Mac, memory and disk are one problem: when RAM runs out, swap grows on the same disk. One guard watches both, with one launchd job and one state file.

**Agents: do not run `df`, `vm_stat`, `top` or mount checks. Read one line:**

```bash
cat ~/.local/state/disk-guard/status
```

It says whether heavy jobs are OK, free disk, swap, pressure, memory per group, unused background processes, the SanDisk, the render queue and which cleanup tiers are on. The same data as JSON, with every session and background process, is in `~/.local/state/disk-guard/status.json`.

## What runs

launchd job `com.rik.disk-guard` runs `disk_guard.py check` at login and **every 2 minutes**. It was 30 minutes; swap and disk can swing within 10. One check takes about 2 s (more on a busy machine). It measures, writes the state file and notifies first. Cleanup comes last and runs **at most every 30 minutes**, because it can take minutes.

Notifications (each repeats every 3 hours while true, never twice within 30 minutes):

- disk under 25 GB; a second one under 8 GB
- SanDisk missing while the render queue has a job
- memory over the limit, with what to stop first
- swap up 2 GB, or disk down 5 GB, within 10 minutes (at most hourly); a disk drop names the largest recently changed file and what holds it open (next section)
- more than 6 live Claude sessions, naming those quiet for 30 minutes

History: `~/.local/state/disk-guard/history.jsonl`, about 3 days. Log: `~/Library/Logs/disk-guard.log` (a line on change, else every 30 minutes). All limits are in `config.json`.

Memory is the **footprint** that Activity Monitor shows, which includes compressed and swapped pages. RSS leaves those out and reads several times too low here. The JSON has both.

macOS can report pressure "warning" for a few seconds when many processes start or stop. A warning counts only if it holds across three readings over 4 s. "Critical" counts at once.

## Disk falling fast: which file (3 Dec 2026)

On 3 Dec a session's shell loop appended a `.txt` file to itself (`cat *.txt >> out.txt` with the output inside the glob). It reached 46 GB in 10 minutes and the disk went from 17.6 to 1.4 GB free. The guard saw the drop but could only say "largest group: web browsers", so finding the file took a manual search.

When the existing fast-disk trigger fires (`disk_drop_gb`, 5 GB within `jump_window_min`, 10 min), `check` now runs `growth.py`: one `find` per folder in `growth_roots` (`~/Documents`, `~/Downloads`) for files over `growth_min_mb` (500) written within the window, skipping `node_modules`, `.git`, `.next` and `.venv` (a scan of `~/Documents` takes about 6 s, 16 s without that), bounded by `growth_budget_s` (15 s; whatever was found by then counts, and the text says when the scan ran out of time). For the largest three it asks `lsof` who holds them open and names the Claude session above that process. The result goes to:

- the **"Memory or disk is moving fast" notification** ("Growing: ~/Documents/x/out.txt is 46.1 GB, written 8s ago, +9.0 GB in 2 min, held open by bash (pid 4242) in session '...'"),
- the **status line** (`DISK FALLING, as of 12:14: ...`, after the free-disk figure),
- **`status.json`** under `growth` (`files[]` with `path`, `size_gb`, `age_s`, `holders`, `session`, and `grew_gb` / `since_s` when the previous scan saw the same file; `roots`, `took_s`, `timed_out`) and `disk_drop_gb`.

The 20 s tick and the checks that see no new drop keep showing it for `growth_keep_min` (30 min), with sizes read again; a file that is gone drops out. If the scan finds nothing it says so ("no file over 500 MB changed in Documents and Downloads ..."), which means the growth is elsewhere (swap files, caches, the Library). A swap climb alone does not scan.

**Notify-only.** `growth.py` only reads: no delete, truncate, move or stop, and a test checks the source for that. There is no new cleanup tier. Whoever owns the session (or Rik) removes the file. Config keys (all optional, defaults in `disk_guard.py`): `growth_roots`, `growth_min_mb`, `growth_budget_s`, `growth_keep_min`. Tests: `GrowthFinder` in `tests/test_guard.py`.

## Guard v2 (27 Nov 2026, branch guard-v2-calibrate-wait-policy)

Design, data and before/after: `docs/2026-11-27-guard-v2.md`. Storage policy: `docs/2026-11-27-storage-policy.md`.

- **Live line:** `com.rik.disk-guard-tick` refreshes the line every 20 s; it starts `as of HH:MM:SS`.
- **Warn band:** the line says `heavy jobs OK, WARN: ...` before any refusal. Swap refuses only when it held at the limit
  for `swap_hold_s`, or at once at `swap_hard_gb`.
- **Waits report:** a queue job the guard holds is listed in the line, in Disk Doctor and in `<state>/waits.jsonl`, with
  what frees it; a notification goes out after 5 min, then every 30.
- **Waiting without polling:** `guard.py wait-for job '<label>' --until done` (or `file <path> --stable 10s`,
  `mount sandisk`, `heavy`, `pid <n>`), started once with run_in_background before the turn ends. It exits when the
  condition holds (0), the job gave up (3), on timeout (4) or a signal (143), and the app wakes the session.
- **One override:** `guard.py override 30m --why "<Rik's words>"` or the switch in Disk Doctor's Now tab. Refusals become
  warnings until it ends; under 3 GB free disk it still refuses. Logged. `# guard-ok:` no longer works.
- **Policy tiers:** `media-work` (new) and `old-renders` (now in `policy.py`, with the live Desk check);
  `disk_guard.py policy --json` is the dry run the app shows.

## Before a heavy job

```bash
python3 ~/Documents/rik-code/projects/disk-doctor/guard/guard.py can-start heavy
```

Exit 0 means go. Exit 75 means no, with one line saying what to stop first. Refused when swap is 8 GB or more, pressure is critical, or the disk has under 8 GB free. (Recalibrated 26 Nov 2026: pressure "warning" is this Mac's normal state with many Claude sessions open, so the first setting, warning plus swap 12 GB, refused every render while swap was near zero and 70 GB of disk was free.) `server` works the same way. For render queue jobs the queue's own 10 GB disk minimum applies first.

## One heavy job at a time

```bash
python3 ~/Documents/rik-code/projects/disk-doctor/guard/guard.py heavy "<project>|<clip>|<part>" -- <command>
```

This is the heavy slot of `clip-desk/render_queue.sh`, not a second lock. It turns off the queue's CPU load guard (`RENDER_QUEUE_MAX_LOAD=999`) unless you set it. Motion jobs keep their own 2 slots. The exit code passes through.

**The memory check is in the queue itself since 26 Nov 2026 (Rik's yes).** Every local job, heavy or motion, from any pipeline, **waits** while the guard's limits are exceeded (swap, pressure or disk under 8 GB) and starts by itself when they clear. The waiting line says why and repeats every 10 min. `--no-wait` exits 75 instead. Remote (Colab) jobs and jobs already inside a slot are not checked. If the guard errors, the queue carries on without it.

- **To let waiting jobs through on Rik's call,** raise the limit in `config.json` (`swap_limit_gb`, `pressure_limit`: 4 means critical only, or `heavy_min_free_gb`). The queue reads it again within seconds. There is no per-job override.
- **To undo,** from `clip-desk/`: `patch -R -p1 < ../disk-doctor/guard/render_queue-memory.patch`
- `tests/test_render_queue.sh` fakes the guard calm (one added `export` line). The wait-then-run cases are in this folder's tests.

`desk.py` does not call the queue, so it needs no change.

## Background processes and sessions

```bash
python3 ~/Documents/rik-code/projects/disk-doctor/guard/guard.py orphans
```

Also `sessions`, `mem`, and `stop <kind>` (a dry run). **Notify-only: `approved_stop_kinds` is empty.** Kinds:

| Kind | What it matches |
|---|---|
| `orphan-headless` | headless browser whose parent is gone, over 10 min old, nothing connected |
| `ended-session-servers` | server whose session is archived, or has no process and the server was quiet 30 min |
| `idle-servers` | server with no outside connection and almost no CPU for 2 hours, as seen by the guard |

Only Rik's yes adds a kind. An approved kind runs by itself, only while memory is over the limit; `stop <kind> --run` stops on request. It sends a normal quit signal, never a force kill, and re-checks connections first. Claude sessions and renders are never stopped.

**Protected: anything on ports 3021 and 3031** (Rik's LF10 and LF11 Studios), with their headless browsers. Protection follows the port number in `config.json`, so add a port when a live Studio moves.

A session with no recorded owner was started in a way that left no session id. "Quiet" counts only time the guard has watched.

## Hooks (not installed)

- `pretooluse-hook.json` checks memory before heavy commands and server starts in Bash, Terminal tabs and `preview_start`. It matches only the program being run, so `grep ffmpeg` or text in a heredoc passes. Stream copies, audio-only jobs and single-frame grabs pass. It costs about 0.1 s, for a pass or a refusal, while the state file is fresh. A refusal takes a few seconds if it has to list processes itself or re-check a pressure warning. If the guard itself errors, the command goes through. It does not see a render hidden in a script with another name; the queue's own check covers those that queue. Override, on Rik's yes only: add `# guard-ok: <why>`.
- `sessionstart-hook.json` prints the state line when a session starts.

Merge either into the existing `hooks` in the settings file. Do not replace the file.

## One cleaner

`cleaner-rule.md` is the proposed rule. Not installed. **Since 26 Nov 2026 this guard is the only thing that watches or deletes on its own.** Disk Doctor.app no longer runs a watcher, sends notifications or keeps a threshold of its own: it is a window onto this guard (next section). `storage-cleanup/tier1.sh` is a stub that prints where the guard is and exits 0; the old script is kept beside it as `tier1.sh.retired-2026-11-26`, not executable. The render queue's disk check (old `work` folders and engine temp folders) is `disk_guard.py queue-prune`, so its delete rules live here too.

## The app is the guard's window

Disk Doctor.app holds no list of paths and no threshold. It asks this folder to scan, to clean and to stop things, so every clean goes through the same protections as the unattended tiers. Every command below prints one JSON document on stdout with `--json`; a failure prints `{"error": "..."}` and exits non-zero (2 for a bad key or value, 1 otherwise). Run them with the temp state and config variables (`DISK_GUARD_STATE`, `DISK_GUARD_CONFIG`, `DISK_GUARD_LOG`) when testing, or they touch the live state.

| Command | Does |
|---|---|
| `disk_guard.py catalog --json [ID...]` | Scan the one list, `catalog.py` (42 categories ported from the app, plus `old-renders` and `delivered-shorts`). Per category: `id, label, group, risk, one_click, method, why, regenerates, size_bytes, paths, blocked, skipped [{path, why}], unattended_tier, approved`. `size_bytes` is what would go now, after skips; `blocked` is set when the whole category is held. A full scan takes 15 to 30 s on a loaded Mac, mostly the two script categories (about 15 s): scan those ids separately to show the rest first. |
| `disk_guard.py manual-clean --json [--dry-run] ID...` | Rik's button: one run, no approval needed, and it never adds a tier to `approved_tiers`. Returns `{dry_run, recovered_bytes, per_category: [{id, recovered_bytes, error, skipped, trashed_bytes}]}`. A real run appends one line to `<state>/manual.jsonl` and one to the log. |
| `disk_guard.py veto --json` | Paths on stdin, one per line. `{"vetoed": [{path, why}]}`: the hard protections, open files, and the Pipeline rules (a file named `FINAL.mp4` or `person.webm`; anything under a folder that holds a `.regression-keep` marker). |
| `disk_guard.py config --json` | The effective config, the tiers, the stop kinds and what is editable (`{type, min, max, choices}` per key). |
| `disk_guard.py config-set KEY JSON_VALUE` | Validate, then write one key of `config.json` (atomic, every other key kept, logged). Editable: `swap_limit_gb` 1 to 64, `pressure_limit` 2 or 4, `threshold_gb` 5 to 400, `critical_gb` 1 to 100, `heavy_min_free_gb` 0 to 100, `session_warn_over` 1 to 50 (whole), `approved_tiers`, `approved_stop_kinds`. Prints `config --json`. |
| `guard.py stop-pid PID --json` | Stop one background tree (dev server, Studio, headless browser) by its root pid, SIGTERM only, through the same re-checks as `stop`: a pid that is not such a tree, a protected port, or a tree something is connected to is refused. `{"stopped": n, "refused": text or null}`; a refusal still exits 0. Needs no `approved_stop_kinds` entry. |
| `disk_guard.py queue-prune [--tmp-only]` | For `render_queue.sh`: `work` and `_work` folders one level under `RENDER_QUEUE_PRUNE_ROOT` with no file changed in `RENDER_QUEUE_PRUNE_HOURS` (24), and `plates-spec-*` in `$TMPDIR` untouched for `RENDER_QUEUE_TMP_HOURS` (24); prints the queue's own lines on stderr, plus `render_queue: left <dir> alone, <why>` for one it keeps. Deletes only inside the resolved prune root and `$TMPDIR`; a symlinked `work` folder is never touched. |

`status.json` also carries `stop_first` (the text a refusal says) and, on each row of `mem.background`, `verdict` (the line `guard.py orphans` prints) and `can_stop` (false when protected or connected). The one-line `status` file is unchanged.

**What one-click covers.** Only categories with `one_click: true`: rebuildable caches of risk 1 whose owning app is not open. Never `node_modules`, the Trash, Codex archives and logs, other logs, opencode snapshots, partial downloads, anything of risk 2 or 3 (iOS simulators, model weights, app data) or the two script categories. Methods: `delete` (removed), `trash` (moved into `~/.Trash`, never `rm`; used for `node_modules`, build output and every category of risk 2 or 3), `tool` (the tool's own clean command: npm, pnpm, uv, pip, bun), `script` (`prune_renders.sh`, `deliver_cleanup.py`, whose dry-run paths are judged first). When "Empty Trash" is in the same run it runs first, so what that run moves to the Trash stays recoverable.

**Hard protections, for every category, tier, manual clean, veto and queue prune.** Never deleted, and never a parent of one: `~/.cache/hyperframes/history`; any folder named `.hyperframes`; `.dmg` and `.pkg` files in `~/Downloads`; `~/Library/Logs/render-queue.jsonl` and `~/Library/Logs/disk-guard.log`; the guard's state folder; `~/Library/Developer/Xcode/Archives` (in no category); `$HOME`, `~/Documents` and `rik-code` themselves; anything outside `$HOME` and the user temp folder (`veto` also allows `/private/tmp`, where the Pipeline tab clears Rik's own render temp folders). Also skipped, with the reason shown: a path with an open file or a working directory inside it (one `lsof` per run; if `lsof` says nothing, nothing is deleted), `node_modules` and build folders while a Node, Bun or Next process works in the project, and an app cache while its app is open (checked per entry: Chrome open does not hold the Dia cache). Symlinks are never followed. `user-logs` deletes only files not modified for 7 days; `agent-cli-versions` keeps the newest version.

**`manual-clean` and `stop-pid` are Rik's buttons. Agents never call them.** An agent that needs space reads `status`, and tells Rik; the unattended tiers stay the only automatic cleaning.

## How this is updated

- **The guard (everything in `guard/`) runs straight from this folder.** A change to `guard/*.py`, to the cleanup list in `catalog.py`, to a protection or to `config.json` is live at the next check (within 2 minutes), the next hook call and the next render queue call. There is no install step. Only a change to `com.rik.disk-guard.plist` needs `disk_guard.py install` again.
- **The app picks up guard changes by itself.** New categories, changed protections and changed limits show at its next scan or refresh, because it asks the guard every time and holds no list of its own.
- **The app's own code (`src/`, `src-tauri/`) needs a rebuild and a reinstall.** One command:

```bash
bash ~/Documents/rik-code/projects/disk-doctor/install-app.sh
```

It asks the guard first, runs the Rust tests, builds the release app, quits the running Disk Doctor, moves the old copy to the Trash and opens the new one. `--when-queue-empty` waits for the render queue first; `--build-only` leaves `/Applications` alone.

- **After a reinstall, macOS asks once: "Disk Doctor would like to access files in your Documents folder".** Press Allow. The guard lives in `~/Documents`, and each local build is signed afresh, so the old permission does not carry over. Until it is answered, every guard call from the app waits: the limits stay on "Reading the limits" and a scan never finishes (seen 26 Nov 2026). The prompt can sit behind a full-screen app.
- **Other pieces that changed with this merge:** `clip-desk/render_queue.sh` calls `queue-prune` (live as soon as the file is saved; running jobs keep the copy they started with), and `storage-cleanup/tier1.sh` is a stub.

## Cleanup tiers

**On since 26 Nov 2026 (Rik's yes): `engine`, `apps` and `icloud`.** They run by themselves, only while free space is under 25 GB. The other four are off. To go back to notify only, set `approved_tiers` to `[]` in `config.json`.

`icloud` clears iCloud Drive's download cache (`~/Library/Caches/CloudKit/com.apple.bird/<account>/Assets` and `MMCS`), which bird never trims: it held 30 GB on 26 Nov while iCloud Drive kept 54 MB of real files on the Mac. It runs only when `brctl status` says every container is caught up (nothing waiting to upload) and the cache is over 2 GB. It stops bird first (`killall bird`; launchd starts it again). Files download again when opened. To go back to notify only, set `approved_tiers` to `[]` in `config.json`.

A delete target is left alone when a process has it open or works inside it, and every delete goes through the hard protections below (`tiers.refusal`). A `.next` folder is also left alone when Node is running from its project (a running `next-server` does not show the project path in its name).

The "is the app open" checks match process names, so they can err on the side of keeping. A shell command that mentions Palmier counts as Palmier being open for that run.

```bash
python3 ~/Documents/rik-code/projects/disk-doctor/guard/disk_guard.py tiers --paths
```

That is a dry run which lists every path. All tiers: `engine`, `packages`, `xcode`, `apps`, `icloud`, `old-renders`, `delivered-shorts`. A tier runs only after Rik says yes and its id is added to `approved_tiers`. `clean <tier> --run` refuses any tier that is not approved.

Never in any tier: `~/.cache/hyperframes/history` (Studio version history), a project's `.hyperframes` folder, and installers in Downloads. The older `storage-cleanup/tier1.sh` does delete these, so do not run it as a shortcut.

## Ejecting the SanDisk

```bash
~/Documents/rik-code/projects/disk-doctor/guard/sandisk-eject
```

1. It holds every local render queue slot, after any running render finishes.
2. If a process still has a file open on the drive, it names the process, ejects nothing and lifts the pause. It never forces.
3. After the eject, the queue stays paused until the drive is back, or until `sandisk-eject --resume`.

`--status` shows whether it is paused. `--dry-run` does everything except eject. The remote (Colab) queue class is not paused. If the holder process dies, the pause lifts by itself. Tested only with a test queue and `--dry-run`; a real eject has not been run.

## Unplug and replug (27 Nov 2026)

`/unplug` and `/replug` (skills in the vault, `.agents/skills/`) run `sandisk_unplug.py`:

| Command | Does |
|---|---|
| `sandisk_unplug.py plan` | What uses the drive: processes with open files on it or naming it in their command, render queue jobs (a `gmp` label counts as needing the drive), and the Claude session above each one. A job started in a Terminal tab gets a guessed owner from a live session title (EP41, S5, LF10), marked "guess". |
| `sandisk_unplug.py unplug` | Writes a manifest to `<state>/unplug/` (mode 600, tokens redacted), sends SIGTERM (children first; GUI apps get a normal Quit), then runs `sandisk-eject`. Exit 3: a render on the drive is running (`--stop-renders` on Rik's yes). Exit 4: a protected Studio holds it (`--include-protected` on Rik's yes). Never a force kill. `--dry-run` stops nothing. |
| `sandisk_unplug.py replug` | Waits up to 60 s for the mount, `sandisk-eject --resume`, reopens quit apps with their files, prints one message per dependent session (`--json` for the skill, which sends them). |
| `sandisk_unplug.py last` | The latest manifest. |

`sandisk-eject` takes `SANDISK_EJECT_SLOT_WAIT=<s>` (unplug sets 8): it waits that long for the queue slots, then leaves the busy ones in line at the front, so a render that does not touch the drive keeps running and the pause gets its slot next. Without it, the eject waited for every running render, and for the memory guard too. Tested 27 Nov on a throwaway queue: the pending slot requests are dropped on the failure path, no leftover holds.

## Install, remove, test

```bash
python3 ~/Documents/rik-code/projects/disk-doctor/guard/disk_guard.py install
```

```bash
python3 ~/Documents/rik-code/projects/disk-doctor/guard/disk_guard.py uninstall
```

```bash
python3 ~/Documents/rik-code/projects/disk-doctor/guard/disk_guard.py test-notify
```

```bash
python3 -B ~/Documents/rik-code/projects/disk-doctor/guard/tests/test_guard.py
```
