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
- swap up 2 GB, or disk down 5 GB, within 10 minutes (at most hourly)
- more than 6 live Claude sessions, naming those quiet for 30 minutes

History: `~/.local/state/disk-guard/history.jsonl`, about 3 days. Log: `~/Library/Logs/disk-guard.log` (a line on change, else every 30 minutes). All limits are in `config.json`.

Memory is the **footprint** that Activity Monitor shows, which includes compressed and swapped pages. RSS leaves those out and reads several times too low here. The JSON has both.

macOS can report pressure "warning" for a few seconds when many processes start or stop. A warning counts only if it holds across three readings over 4 s. "Critical" counts at once.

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

`cleaner-rule.md` is the proposed rule. Not installed. These also delete or watch on their own today: the render queue's disk check (old `work` folders and engine temp folders, when under 10 GB free), Disk Doctor.app's 20 GB watcher, and `storage-cleanup/tier1.sh` when someone runs it.

## Cleanup tiers

**On since 26 Nov 2026 (Rik's yes): `engine`, `apps` and `icloud`.** They run by themselves, only while free space is under 25 GB. The other four are off. To go back to notify only, set `approved_tiers` to `[]` in `config.json`.

`icloud` clears iCloud Drive's download cache (`~/Library/Caches/CloudKit/com.apple.bird/<account>/Assets` and `MMCS`), which bird never trims: it held 30 GB on 26 Nov while iCloud Drive kept 54 MB of real files on the Mac. It runs only when `brctl status` says every container is caught up (nothing waiting to upload) and the cache is over 2 GB. It stops bird first (`killall bird`; launchd starts it again). Files download again when opened. To go back to notify only, set `approved_tiers` to `[]` in `config.json`.

A delete target is left alone when a process has it open or works inside it. A `.next` folder is also left alone when Node is running from its project (a running `next-server` does not show the project path in its name).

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
