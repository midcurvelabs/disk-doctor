# Disk Doctor

> CleanMyMac for the vibe coding era.

> Since 26 Nov 2026 this build is the window of the machine guard in `guard/`: the guard owns the cleanup catalog, the limits and every protection, and runs the only background watcher. The app scans and cleans through it and edits its config. See [`guard/README.md`](guard/README.md) and the [design doc](docs/2026-11-26-one-engine-design.md).

A macOS menubar app that audits and cleans the caches generic Mac cleaners miss, Claude Code agent VMs, opencode session snapshots, `node_modules` across many projects, Ollama models, Electron app partitions, Xcode artifacts, and the usual suspects.

Built in a day as Ship Season 01, Day 6. See the field-notes presentation: [when-claude-got-weak.html](https://github.com/midcurvelabs/disk-doctor#story).

## What it knows about

**40+ cache categories**, grouped into three cleanup tiers. Highlights:

| Group | Examples |
|---|---|
| **Package managers** | npm, pnpm store, Yarn, Bun, pip, uv, Poetry, Conda, Cargo, Go, Gradle, Maven, Composer, NuGet, sbt |
| **AI / agent tools** | Claude Code agent VM, opencode snapshots, Codex sessions, Ollama models, Hugging Face / PyTorch / TensorFlow / W&B model caches, Copilot |
| **Build tooling** | Vite, webpack, Turborepo, Parcel, ESLint, Prettier, tsc, `node_modules` + build artifacts (`.next`, `dist`, `target`, `.venv`) across every project |
| **Xcode & Apple** | DerivedData, Archives, device support, iOS Simulators, QuickLook thumbnails |
| **Browsers** | Chrome, Brave, Dia, Edge, Firefox, Safari, Arc, Chromium, Comet caches |
| **Desktop apps** | Descript, Notion, Slack, Discord, Stremio, VS Code, Cursor, Zed, JetBrains, Adobe, Figma, Sketch, DaVinci, Postman, Insomnia, TablePlus |
| **DevOps & containers** | Docker buildx, Terraform, Bazel, SonarLint, Playwright / Puppeteer browser binaries, Homebrew downloads |
| **System** | user logs, crash/diagnostic reports, incomplete downloads, saved application state, Trash |

The full catalog lives in `guard/catalog.py`, one entry per category. Adding a new one is one entry there.

Catalog path knowledge informed by the [Mole](https://github.com/tw93/Mole) project (MIT).

## Install

Download the latest `.dmg` from [Releases](../../releases), drag Disk Doctor into Applications and open it. The download carries its own copy of the guard, so scanning, cleaning and the Memory tab work with nothing else installed. It needs Python 3, which the Xcode Command Line Tools provide (`xcode-select --install`). The build is not notarized yet: see the release notes for the one-line first-launch step.

A download never cleans on its own. The unattended guard (launchd, limits for heavy jobs, auto-clean of the groups you approve) is a source install: see [`guard/README.md`](guard/README.md).

On Rik's Mac: `bash install-app.sh` rebuilds the app and replaces the copy in `/Applications` (see "How this is updated" in [`guard/README.md`](guard/README.md)). The guard itself needs no install after a change. With the source checkout in place the app talks to that guard, not to its bundled copy.

Or build from source:

```bash
git clone https://github.com/midcurvelabs/disk-doctor
cd disk-doctor
pnpm install
pnpm tauri dev      # local dev
pnpm tauri build    # release app in src-tauri/target/release/bundle/
```

Requires Node 20+, Rust 1.78+, pnpm, macOS 13+.

## How it works

- **Read-only by default.** Disk Doctor lists what it finds; nothing leaves your machine without your click. Only the guard runs unattended, and only the groups you approve in the Memory tab.
- **Risk levels.** Risk 1 is pure caches that regenerate. Risk 2 is larger artifacts that rebuild on next use. Risk 3 is user-judgment calls. The one-click button covers only rebuildable caches the guard marks one-click.
- **Refuses to clean what is in use.** An open app, a file in use or a project with a running Node process is skipped, with the reason shown on the row. Protected paths are never deleted.
- **Memory tab.** Swap, pressure, memory per group, live Claude sessions and background processes from the guard, with its limits and approvals.
- **History on disk.** Every cleanup writes a line to `~/Library/Application Support/disk-doctor/history.json`.

## NON-Goals

- Windows / Linux.
- Anything outside `$HOME`, no `/Library`, no `/private/var`, no system caches.
- Browser user-data dirs (history, bookmarks, logins), caches only.
- Login Items / Launch Agent management.
- Notifications. The app sends none; the guard does.

## License

MIT. See [LICENSE](./LICENSE).

## Story

Built in a day after a 73% full disk plus 90 MCP servers crashed Claude Code mid-task. The diagnosis and cleanup story is in the Ship Season presentation. The app is the lesson productised.

,  Rik · 2026
