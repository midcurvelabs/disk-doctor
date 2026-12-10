# Disk Doctor: CLAUDE.md

## Project
Since 26 Nov 2026 this app is the window of the machine guard in `guard/` (design: `docs/2026-11-26-one-engine-design.md`, guard docs: `guard/README.md`). The guard is the one engine and the only unattended process (launchd): limits, admission, auto-clean, the cleanup catalog and every protection. The app asks it to scan and clean, shows its state and writes its config. The app has no watcher, no notification code and no list of paths. Never touch `guard/` from an app task.

Ship Season 01, Day 6. Tauri 2 + Rust + React menubar app for macOS that audits and cleans agent-era developer cruft (Claude VMs, opencode snapshots, node_modules across many projects, Ollama models, Electron partitions, Xcode caches, browser caches). Spec lives at `~/Documents/rik-docs/02_projects/midcurved-media/ship-season-01/builds/06-disk-doctor/prd.md`, read it first.

## Stack (locked, do not change without asking)
- Tauri 2.x · Rust 1.78+ · pnpm
- React 18 · TypeScript 5 · Vite 5
- Tailwind v4 · shadcn-style components · Lucide icons
- Zustand for frontend state
- JSON file at `~/Library/Application Support/disk-doctor/history.json`
- macOS 13+ universal (arm64 + x86_64)

## What we are NOT building (NON-GOALS for v1)
- Windows or Linux support
- Cleaning anything outside `~` (no `/Library`, no `/private/var`, no system caches). Exception (Rik, 24 Oct 2026): the Pipeline tab may clean the user's own items in `/private/tmp` and copy to the backup drive (`/Volumes/...`), see below
- Touching browser user-data dirs (caches only)
- Login Items / Launch Agents management
- Auto-clean scheduling inside the app: out. Only the guard cleans unattended, and only the tiers in its `approved_tiers`; every clean the app starts is one click by Rik
- Telemetry, auth, paywall, plugin ecosystem, all post-launch

## Source of truth
The cleanup catalog is `guard/catalog.py` (42 categories, ported from the old `catalog.rs`; entries that the guard's unattended tiers also use are built from the same entry in `guard/tiers.py`). Adding a category = one entry there, never in the app. Keep entries grouped and risk-rated; never invent unsafe paths.

## Safety contract
The contract lives in the guard and is enforced there, not in the app:
1. Hard protections that no category and no `veto` call may delete: `~/.cache/hyperframes/history`, any `.hyperframes` folder, `.dmg` and `.pkg` in `~/Downloads`, the two protected logs, the guard's state folder, Xcode Archives, `$HOME`, `~/Documents`, `rik-code`, and anything outside `$HOME` and the user temp folder.
2. In-use check: a path with an open file or a working directory inside it is skipped with the reason; build folders are skipped while a Node, Bun or Next process works in the project.
3. Owning-app check per entry (each browser cache is skipped only while that browser is open).
4. `one_click` is true only for rebuildable caches. The app's one-click button covers only `one_click` categories with `blocked` null and size over 0.
5. Trash method moves into `~/.Trash`, never `rm`. Every cleanup writes a record to `history.json` (app side) and `manual.jsonl` (guard side).
6. A button press allows that one run. It never adds anything to `approved_tiers`; approvals are separate switches in the Memory tab, written to the guard's `config.json`.
7. Stopping a process is one button per tree (`guard.py stop-pid`), refused by the guard for protected ports and connected trees. Claude sessions are listed only; Rik archives them in Claude.
8. The Pipeline tab sends every candidate file to `disk_guard.py veto --json` before any trash or offload (dry runs too) and keeps what it names ("kept by the guard: <why> (<file>)"). If the guard cannot be reached the run is refused. A `whole` item that loses a file is not trashed as a folder: its other files are trashed one by one and the folder stays.

## Today's ship bar
See §11 of prd.md (P0 acceptance checklist). If a change doesn't help check one of those boxes, defer it to P1.

## Style
- The look is native macOS (Rik, 26 Nov 2026). The approved prototype is the spec: `docs/prototypes/native-look-memory.html`. System font at Apple's sizes (13 text, 11 notes), system colours, grouped inset lists as in System Settings, switches for settings that apply at once, checkboxes for picking things to clean, one blue button per screen.
- All of it lives in `src/styles.css` (tokens for light and dark, then the component classes) and `src/components/ui.tsx` (Section, Group, Switch, Notice, Waiting). Use those; do not style a new control from scratch.
- The window is transparent with macOS vibrancy behind it (`windowEffects` in `tauri.conf.json`); `body` only adds a tint. The toolbar is 52 px with the tab picker in the centre and the open tab's own actions on the right; `trafficLightPosition` centres the traffic lights in it.
- Big numbers, calm UI. No emojis in UI.
- Tabular numerals everywhere a size or percentage appears (class `num`), in the system font, not monospace.
- Light / dark mode auto-follow system. Text in a status colour uses `text-good`, `text-warn`, `text-bad` (readable in light mode); dots and bars use the plain system colours.
- Look at a change without a build: `pnpm dev` and open `http://localhost:1420` in a browser. With no Tauri runtime the page loads made-up data from `src/preview.ts` (dev only, not in the built app); add `?refused` or `?low` for those states. Ask `guard.py can-start server` first.

## Build & run
```bash
pnpm install
pnpm tauri dev           # local
pnpm tauri build         # universal release
```

## Pipeline tab (24 Oct 2026, changed 26 Nov 2026)
Workflow-aware leftovers for Rik's video pipeline (RikGPT shorts, motion renders, render temp, Clip Desk boards, Codex logs). Code: `src-tauri/src/pipeline.rs`, UI `src/components/PipelineView.tsx`. Rules are data in `~/Library/Application Support/disk-doctor/pipeline.json` (seeded from `Config::default()` on first run; a new folder = one JSON rule, no code). Rule ids in `RETIRED_RULES` (`shorts-intermediates`, now the guard's `delivered-shorts` category) are dropped when the file is loaded; the file itself is not rewritten.
- Gate: an item is offered only when its short is finished in a run-state file (`done_stages`) or nothing in it changed for `min_age_days`.
- `trash` rules move files to the Trash. `offload` rules copy to the backup drive (`backup.root`/`offload_dir`/<rule>/<item>/), verify sha256, then trash the local file; a byte-identical copy already anywhere on the drive is reused (no copy). Nothing is removed before verification.
- The Pipeline watcher is gone. The tray (lib.rs) reads the guard's `status.json` every 30 s: title is free GB, ` !` when low, ` ×` when heavy jobs are refused, ` ?` when the state file is over 10 minutes old or missing (then `df`). The app sends no notifications and never cleans on its own. `threshold_gb` and `notify_every_hours` stay in `pipeline.json` only so old files load; the warn-under line is the guard's `threshold_gb` (read through `config --json`, written through `config-set`).
- `run_with` takes the veto as a parameter, so tests run without the guard (`cargo test --lib pipeline`).
- Check rules without the app: `cd src-tauri && cargo run --example pipeline_dry`.
- Release builds keep build-time code unstripped (`[profile.release.build-override] strip = false`): `strip = true` corrupts proc-macro dylibs on macOS 27.
- Before any cargo, pnpm build or other heavy start, run `guard/guard.py can-start heavy`; use `cargo ... -j 4`.

## Tauri command surface
`guard.rs` runs `python3 -B <guard>/<script> <args>` (the first of `/usr/local/bin`, `/opt/homebrew/bin`, `/usr/bin` that has `python3`; folder from `DISK_GUARD_DIR`, state from `DISK_GUARD_STATE`) and turns an `{"error": ...}` document or a non-zero exit into `Err(String)`. Every call has a time limit (`limit_for`: 20 s for config, 180 s for a scan, 30 min for a clean, 60 s for the rest); at the limit the call is stopped and the error names the command and the macOS Documents access question. Opening the app again while it runs (`RunEvent::Reopen`) shows the window.

Which guard (v0.2.0, `pick_guard`): `DISK_GUARD_DIR` if set, else the source checkout at `~/Documents/rik-code/projects/disk-doctor/guard` if it is there (Rik's Mac: nothing changed), else the copy inside the app (`Contents/Resources/guard`, the `*.py` files, listed under `bundle.resources` in `tauri.conf.json`). With the bundled copy the app also sets `DISK_GUARD_CONFIG` to `~/Library/Application Support/disk-doctor/guard-config.json`, so the bundle is never written to; that file starts from the guard's built-in defaults (no approved tiers) and no launchd job exists, so a download never cleans unattended. With the bundled copy the app also measures the state itself (`refresh_state_if_stale`: `disk_guard.py line` when `status.json` is missing or over 2 minutes old, from the tray loop and `guard_status`), because no launchd job writes it; with the checkout the app still never measures on its own. This is what makes a release `.dmg` work on another Mac.
```rust
// Guard
guard_status() -> Value                      // status.json plus age_s
guard_refresh() -> Value                     // disk_guard.py line, then the status
guard_config() -> Value                      // disk_guard.py config --json
guard_set_config(key: String, value: Value) -> Value   // config-set KEY JSON
guard_stop(pid: u32) -> Value                // guard.py stop-pid PID --json -> {stopped, refused}
// Disk tab (the guard's catalog and manual-clean)
disk_status() -> DiskStatus                  // free space from `df -k /`, same as the guard
scan_all(ids: Option<Vec<String>>) -> Vec<Value>   // catalog --json [ID...]; the window scans the slow script categories in a second call
scan_one(id: String) -> Value
clean(ids: Vec<String>, dry_run: bool) -> Value        // manual-clean --json, then history
history() -> Vec<CleanRecord>
open_in_finder(path: String) -> ()
open_activity_monitor() -> ()
// Pipeline tab
pipeline_scan() -> Scan
pipeline_run(ids: Vec<String>, dry_run: bool) -> RunResult   // emits pipeline-progress
pipeline_set_threshold(gb: u64) -> ()        // writes the guard's threshold_gb
pipeline_edit_rules() -> ()
empty_trash() -> u64
```
Removed on 26 Nov 2026: `memory_pressure`, `top_processes`, `quit_process`, `catalog.rs`, `clean.rs`, `scanner.rs`, `memory.rs`, `tauri-plugin-notification`.

Do not add commands without updating the design doc.

## Disk tab
One free-space number: the guard's `free_gb` (headline, bar and "used"); `df` only while the state file is missing. A scan runs in two steps once the window knows the list (kept in `localStorage` for a day, display only): the quick categories first, then the `method: "script"` ones, whose rows show "Scanning" until they answer. A first scan, or one after the guard's list changed, is one full call.

## Memory tab
Everything comes from the guard's `status.json` (polled through `guard_status` every 10 s while the tab is open; Refresh calls `guard_refresh`): swap, pressure, memory per group, biggest other apps, live Claude sessions (listed only), background processes with the guard's `verdict` and a Stop button (disabled unless `can_stop`), and the limits and both approval lists (`approved_tiers`, `approved_stop_kinds`) written with `guard_set_config`. The app keeps no thresholds of its own. Every tab shows the refusal line when `blockers` is not empty.
