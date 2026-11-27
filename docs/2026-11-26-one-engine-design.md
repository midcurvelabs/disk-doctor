# One engine: Disk Doctor becomes the guard's window (26 Nov 2026)

Approved by Rik on 26 Nov 2026 ("Yes, all of it"). This file is the build spec and the contract between the guard
(Python, `guard/`) and the app (Rust in `src-tauri/`, React in `src/`).

## Why

Two tools watched the same 16 GB Mac. They disagreed on free space, on memory limits and on what is safe to delete, and
the app's one-click clean could delete live project files (all `node_modules` under Documents, `~/Library/Logs`, browser
caches of open browsers, the Trash in the same click). Rik wants one product with one engine.

## Decisions

- The guard is the only thing that runs unattended (launchd, limits, admission, auto-clean). Nothing in the app runs a
  watcher, sends a notification or keeps its own threshold.
- One cleanup list, in the guard (`guard/catalog.py`). The app holds no list of paths. It asks the guard to scan and to
  clean, so every clean goes through the guard's protections.
- A button press in the app allows that one run. It never adds anything to `approved_tiers`. Approvals for unattended
  cleaning and for auto-stop are separate switches in the Memory tab, written to `config.json`.
- Stopping a process is a button Rik presses, one tree at a time. Claude sessions are listed only: Rik archives them in
  Claude. The app never edits Claude's session files.
- Personal build: local commits only, no push, no release.

Approaches considered: (A, chosen) the guard owns the list and does the deleting; (B) the guard generates a list the
app still deletes with, which writes every protection twice; (C) the app's Rust catalog is the master, which makes the
unattended cleaner depend on a built app.

## Non-goals

No new cleanup categories. No change to what the unattended tiers delete. No change to the render queue's limits. No
archive button for Claude sessions. No change to `batch_end.sh` or to the 6 GB and 8 GB checks in other scripts.

## Guard side

Paths: guard folder `~/Documents/rik-code/projects/disk-doctor/guard` (the app honours `DISK_GUARD_DIR`), interpreter
`/usr/local/bin/python3 -B`, state `~/.local/state/disk-guard` (`DISK_GUARD_STATE`), config `guard/config.json`
(`DISK_GUARD_CONFIG`). Every command below prints one JSON document on stdout when given `--json`, exits 0 on success,
and prints `{"error": "..."}` with a non-zero exit on failure.

### G1. `catalog.py`: the one list

Port the 42 categories of `src-tauri/src/catalog.rs` as data: `id`, `label`, `group` (section title), `risk` (1 safe,
2 confirm, 3 your call: the app's old "tier" number, renamed so "tier" only means an unattended group), `why`,
`regenerates`, `one_click` (bool), `method` (`delete`, `trash`, `tool`, `script`), and its source.

One definition per thing. Where the guard's tiers already define an item, the category is built from that same entry
function in `tiers.py` and adds no paths of its own: npm cache and `npx` installs, pnpm store (prune only), uv, pip,
bun, cargo registry cache, Xcode DerivedData untouched 2+ days, Chrome and Dia caches, `.next` folders. Give the entries
in `tiers.py` stable ids so a category can name them. The unattended tiers keep their exact present behaviour.
The two script tiers (`old-renders`, `delivered-shorts`) appear as categories too (`method: script`, risk 3 and 2,
`one_click` false). `delivered-shorts` replaces the Pipeline rule "Edit intermediates of finished shorts".

Safety rules for every category, enforced in the guard, not in the app:

1. Hard protections, never deleted by any path of any category or by `veto` below: `~/.cache/hyperframes/history`; any
   folder named `.hyperframes`; `.dmg` and `.pkg` files in `~/Downloads`; `~/Library/Logs/render-queue.jsonl` and
   `~/Library/Logs/disk-guard.log`; the guard's state folder; `~/Library/Developer/Xcode/Archives`; `$HOME`,
   `~/Documents`, `rik-code` themselves; anything outside `$HOME` and the user temp folder.
2. In-use check: a path with an open file or a working directory inside it (one `lsof` per run, as `tiers.plan` does)
   is skipped with the reason. `node_modules` and build folders are also skipped when a Node, Bun or Next process works
   in the project (the rule `node_project_user` already applies to `.next`).
3. Owning-app check per entry, not per category: each browser cache is skipped only while that browser is open.
4. `one_click` is true only for rebuildable caches. False for `node_modules`, Trash, Codex archives and logs, iOS
   simulators, model weights, anything risk 2 or 3, and the script tiers.
5. `user-logs` deletes files in `~/Library/Logs` not modified for 7 days, never the folder, never the two protected
   logs. `agent-cli-versions` keeps the newest version folder.
6. Trash method: move into `~/.Trash` (rename with a collision suffix), never `rm`. Used for `node_modules`, project
   build output and everything risk 2 or 3 that the old app trashed. When "Empty Trash" is in the same run it runs
   first, so what that run moves to the Trash stays recoverable.
7. Xcode Archives are not in any category.

### G2. Commands for the app

| Command | Does |
|---|---|
| `disk_guard.py catalog --json [ID...]` | Scan. `{"at", "categories": [{id, label, group, risk, one_click, method, why, regenerates, size_bytes, paths: [str], blocked: str or null, skipped: [{path, why}], unattended_tier: str or null, approved: bool}]}`. `size_bytes` is what would go now, after skips. `blocked` is set when the whole category is held (owning app open, script refused). |
| `disk_guard.py manual-clean --json [--dry-run] ID...` | The app's button, one run, no approval needed. `{"dry_run", "recovered_bytes", "per_category": [{id, recovered_bytes, error: str or null, skipped: [{path, why}]}]}`. Appends one JSON line per run to `<state>/manual.jsonl` and a line to the guard log. Agents never call it. |
| `disk_guard.py veto --json` | Paths on stdin, one per line. `{"vetoed": [{path, why}]}`: rule 1, open files, plus the Pipeline rules: a file named `FINAL.mp4` or `person.webm`, and anything in a recording folder that holds a `.regression-keep` marker. |
| `disk_guard.py config --json` | `{"config": {...effective...}, "tiers": [{id, title, cost}], "stop_kinds": [{id, description}], "editable": {key: {type, min, max, choices}}}` |
| `disk_guard.py config-set KEY JSON_VALUE` | Validates and writes `config.json` atomically, keeps every other key, logs the change. Editable: `swap_limit_gb` (1 to 64), `pressure_limit` (2 or 4), `threshold_gb` (5 to 400), `critical_gb` (1 to 100), `heavy_min_free_gb` (0 to 100), `session_warn_over` (1 to 50), `approved_tiers` (subset of the tier ids), `approved_stop_kinds` (subset of the stop kinds). Prints the same document as `config --json`. Exit 2 on a bad key or value. |
| `guard.py stop-pid PID --json` | Stops one background tree (a dev server, Studio or headless browser from the current snapshot) by its root pid. Refuses a pid that is not such a tree, a protected port, or a tree something is connected to. SIGTERM only, same re-checks as `machine.stop`. `{"stopped": n, "refused": str or null}`. Needs no entry in `approved_stop_kinds`: it is Rik's click. |
| `disk_guard.py queue-prune [--tmp-only]` | For `render_queue.sh`: the queue's two cleanups with their present age rules (`work` and `_work` one level under `RENDER_QUEUE_PRUNE_ROOT` with no file changed in `RENDER_QUEUE_PRUNE_HOURS`, default 24; `plates-spec-*` in `$TMPDIR` untouched for `RENDER_QUEUE_TMP_HOURS`, default 24), plus the in-use check and rule 1. Prints the queue's present lines on stderr (`render_queue: pruned stale cache <dir> (<size>)`, `render_queue: swept N stale engine temp folders from $TMPDIR`). Runs `lsof` only when there is a candidate, so the common case costs about 0.1 s. |

### G3. State file additions

`status.json` gains, written by every `check` and `line`: `stop_first` (the text of `machine.stop_first`, when the
process picture exists), and on each row of `mem.background` a `verdict` (the text `guard.py orphans` prints) and
`can_stop` (false when protected, connected or not a background tree). The one-line `status` file does not change.

### G4. Tests

New test classes appended to `guard/tests/test_guard.py` (do not rewrite existing tests; another thread is editing
them). Everything in throwaway folders with module paths patched, as `ICloudTier` does. Cover at least: every hard
protection of rule 1 is refused by `manual-clean` and listed by `veto`; a category with an open file is skipped; Trash
runs first; `one_click` is false for the ids in rule 4; unattended `plan()` output for `engine`, `packages`, `xcode`,
`apps` is unchanged by the entry ids; `config-set` validation and round trip, and a changed `swap_limit_gb` flips a
`can-start` answer; `stop-pid` refuses a protected port and an unknown pid and stops a dummy; `queue-prune` removes an
old `work` folder, keeps a fresh one and keeps one with an open file.

## App side

- **Remove:** `catalog.rs`, `clean.rs`, `scanner.rs`, the watcher and notification in `lib.rs`, the
  `tauri-plugin-notification` dependency and its capability, `memory_pressure`, `top_processes`, `quit_process` and the
  quit-by-name UI.
- **Add `guard.rs`:** finds the guard folder, runs a guard command and parses its JSON, reads `status.json` with its age.
- **Commands:** `guard_status` (the state JSON plus `age_s`), `guard_refresh` (runs `disk_guard.py line`, then returns
  the state), `guard_config`, `guard_set_config(key, value)`, `guard_stop(pid)`; `scan_all`, `scan_one`, `clean` keep
  their names and call `catalog` and `manual-clean` (then record history as today); `disk_status` reports the same free
  space as the guard (`df -k /`, not sysinfo's purgeable-inclusive number).
  Since the native-look rebuild (26 Nov, evening): `scan_all` takes optional `ids` (`catalog --json ID...`) so the window
  can scan the two slow script categories in a second call; every guard call has a time limit; the Disk tab shows one
  free-space number, the guard's.
- **Tray:** every 30 s read `status.json`. Title is free GB; ` !` when low, ` ×` when the guard is refusing heavy jobs,
  ` ?` when the state file is over 10 minutes old.
- **Pipeline tab:** drop the retired rule id `shorts-intermediates` when loading `pipeline.json` (the user's file is not
  rewritten); the threshold shown and edited is the guard's `threshold_gb`; before any trash or offload, send the file
  list to `veto` and keep what it names, reporting each as "kept by the guard: <why>". If the guard cannot be reached,
  the run is refused.
- **Disk tab:** rows grouped by risk as today. The one-click button covers only `one_click` categories that are not
  blocked. Each row shows what was skipped and why. Free space and the low line come from the guard.
- **Memory tab (new content):** swap used and limit, pressure, RAM free; memory per group (footprint, in RAM, count);
  biggest other apps; live Claude sessions, longest idle first, with "archive it in Claude" as the action; background
  processes with verdict and a Stop button (confirm first, disabled with the reason when `can_stop` is false); the
  limits and both approval lists, each change written through `guard_set_config`; "as of" time and a Refresh button.
- **Refusal line:** on every tab, when `blockers` is not empty: "Heavy jobs are being refused: <blockers>. Stop first:
  <stop_first>."
- Style: no emojis, tabular numerals, no em dashes in any copy.

## Retire the duplicates

- `storage-cleanup/tier1.sh` becomes a stub that prints where the guard is and exits 0; the old script is kept beside
  it as `tier1.sh.retired-2026-11-26` with its execute bit off (that folder is not a git repo).
- `clip-desk/render_queue.sh`: `prune_work` and `sweep_tmp` become one call each to `queue-prune`. Same triggers, same
  10 GB minimum. If the guard errors, nothing is deleted and the queue carries on. The file is swapped in whole.

## Done

One background watcher (launchd list, app has no notification code); Memory tab numbers match `guard.py mem`; a limit
changed in the app arrives in `config.json` and changes a `can-start` answer; guard tests and the app build pass;
READMEs updated; the installed app replaced; local commits only.
