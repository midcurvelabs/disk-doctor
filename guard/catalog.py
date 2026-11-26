"""The one cleanup list (26 Nov 2026). Disk Doctor.app, the guard's tiers and manual cleaning all use it; the app holds
no list of paths of its own and asks the guard to scan (`disk_guard.py catalog`) and to clean (`manual-clean`).

Ported from the app's old Rust catalog (42 categories) plus the two script tiers. Where tiers.py already defines an item,
the category is built from that same tier entry (by its stable id) and adds no paths of its own, so the unattended tiers
and the app can never disagree about what npm's cache or a Chrome cache is. A button press cleans once and never adds a
tier to approved_tiers.

Safety rules, enforced here and in tiers.py, never in the app:
  1. hard protections (tiers.refusal): hyperframes history and `.hyperframes` folders, installers in Downloads, the
     queue's history and the guard's log, the guard's state folder, Xcode Archives, $HOME/Documents/rik-code themselves,
     anything outside $HOME and the user temp folder, and any folder that holds one of those
  2. a path with an open file or a working directory inside it is skipped (one lsof per run); node_modules and build
     folders are also skipped while a Node, Bun or Next process works in the project
  3. the owning app is checked per entry, not per category
  4. one_click only for rebuildable caches
  5. user-logs deletes files not modified for 7 days, never the folder or the two protected logs; agent-cli-versions
     keeps the newest version
  6. method "trash" moves into ~/.Trash (never rm); "Empty Trash", when in the same run, runs first
  7. Xcode Archives are in no category
Symlinks are never followed. Sizes are bytes on disk (tiers.size).
"""
from __future__ import annotations

import glob as globmod
import os
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import tiers

DAY = 86400
LOG_AGE = 7 * DAY
WALK_ROOTS = ("Code", "code", "Projects", "projects", "Developer", "dev", "src", "repos", "work", "git", "github",
              "Sites", "Documents", "Desktop")
BUILD_ROOTS = WALK_ROOTS[:8]
WALK_SKIP = {".git", ".Trash", "Library"}
WALK_DEPTH = 8
WALK_NAMES = {"node_modules", "dist", "target", ".venv", ".turbo"}
# a folder with one of these names only counts when its project shows what built it, so a data folder that happens to
# be called "dist" or "target" is never offered
WALK_NEEDS = {"dist": ("package.json",), "target": ("Cargo.toml", "pom.xml", "build.gradle", "build.gradle.kts")}

G_PKG, G_AI, G_XCODE = "Package managers and language caches", "AI and agent tools", "Xcode and Apple developer"
G_WEB, G_APPS, G_OPS = "Browsers", "Desktop-app caches", "Containers and DevOps"
G_BUILD, G_SYS, G_PIPE = "Project build artifacts", "System and misc", "Render and shorts leftovers"

TOOL_ENTRIES = {"npm-cache", "pnpm-store", "uv-cache", "pip-cache", "bun-cache"}     # cleaned by the tool's own command
TRASH_IDS = {"node-modules", "project-build-artifacts"}
# Rule 4. Everything of risk 2 or 3 is false as well, and so are the script categories.
NOT_ONE_CLICK = {"node-modules", "trash", "codex-archived", "user-logs", "diagnostic-reports", "opencode-snapshots",
                 "incomplete-downloads"}


def E(tier, eid):
    return {"k": "entry", "tier": tier, "id": eid}


def P(*paths, app=(), contents=False):
    """Paths relative to $HOME (absolute if they start with '/'; `*` globs allowed). app: lowercase process names whose
    presence holds just these paths. contents: delete what is inside the folder, never the folder."""
    return {"k": "paths", "paths": paths, "app": tuple(app), "contents": contents}


def S(names, roots):
    return {"k": "walk", "names": tuple(names), "roots": tuple(roots)}


def F(name):
    return {"k": "find", "name": name}


CATEGORIES: list[dict] = []


def C(id, label, group, risk, why, regenerates, *parts, app=()):
    parts = [{**p, "app": p["app"] or tuple(app)} if p["k"] == "paths" else p for p in parts]
    entries = [p for p in parts if p["k"] == "entry"]
    if any(p["tier"] in tiers.SCRIPT_TIERS for p in entries):
        method = "script"
    elif any(p["id"] in TOOL_ENTRIES for p in entries):
        method = "tool"
    elif risk >= 2 or id in TRASH_IDS:
        method = "trash"
    else:
        method = "delete"
    CATEGORIES.append({"id": id, "label": label, "group": group, "risk": risk, "why": why, "regenerates": regenerates,
                       "parts": parts, "method": method,
                       "one_click": risk == 1 and method != "script" and id not in NOT_ONE_CLICK,
                       "tier": next((p["tier"] for p in entries), None)})


# ---------------------------------------------------------------- package managers and language caches
C("npm-cache", "npm package cache", G_PKG, 1, "Every npm package version you have installed, kept in case you reinstall it.",
  "npm rebuilds the cache on the next install.", E("packages", "npm-cache"), E("packages", "npx"))
C("pnpm-store", "pnpm store (unreferenced packages only)", G_PKG, 1,
  "pnpm's global package store. Only packages no project uses are removed; the size is the whole store, so less is freed.",
  "pnpm refetches packages on the next install.", E("packages", "pnpm-store"))
C("yarn-cache", "Yarn package cache", G_PKG, 1, "Yarn's global package cache.", "Yarn refetches on the next install.",
  P(".yarn/cache", "Library/Caches/Yarn"))
C("bun-cache", "Bun install cache", G_PKG, 1, "Bun's package install cache.", "Bun refetches on the next install.",
  E("packages", "bun-cache"))
C("js-tooling-caches", "JS build-tool caches (Vite, webpack, Turbo, ESLint)", G_PKG, 1,
  "Incremental build caches for Vite, webpack, Turborepo, Parcel, ESLint, Prettier and tsc.",
  "Each tool rebuilds its cache on the next run.",
  P(".cache/vite", ".vite/cache", ".cache/webpack", ".turbo/cache", ".parcel-cache", ".cache/eslint",
    ".cache/prettier", ".cache/typescript", ".cache/node-gyp", ".node-gyp", ".cache/node/corepack"))
C("pip-cache", "pip package cache", G_PKG, 1, "Python package wheels cache.", "pip refetches on the next install.",
  E("packages", "pip-cache"))
C("python-tool-caches", "Python tool caches (uv, Poetry, mypy, Ruff, pytest)", G_PKG, 1,
  "Caches for uv, Poetry, mypy, Ruff, pytest and pre-commit.", "Each tool rebuilds its cache on the next run.",
  E("packages", "uv-cache"), P(".cache/poetry", "Library/Caches/pypoetry", ".cache/mypy", ".cache/ruff", ".pytest_cache",
                                ".cache/pre-commit"))
C("conda-pkgs", "Conda package cache", G_PKG, 2, "Downloaded Conda packages across every Conda install.",
  "Conda re-downloads packages when an environment needs them.",
  P(".conda/pkgs", "miniconda3/pkgs", "anaconda3/pkgs", "miniforge3/pkgs", "mambaforge/pkgs"))
C("cargo-cache", "Rust and Cargo registry cache", G_PKG, 1,
  "Cargo's downloaded crate sources and git checkouts, plus node-gyp headers.", "Cargo refetches crates on the next build.",
  E("packages", "cargo-registry"), P(".cargo/git", ".rustup/downloads"))
C("go-cache", "Go build and module cache", G_PKG, 1, "Go's compiled-object cache and downloaded module zips.",
  "Go rebuilds and refetches on the next build.", P("Library/Caches/go-build", "go/pkg/mod/cache"))
C("gradle-cache", "Gradle caches", G_PKG, 2, "Gradle's dependency and build caches. Common in Android and JVM projects.",
  "Gradle rebuilds on the next build (the first build is slower).", P(".gradle/caches", ".gradle/daemon", ".gradle/workers"))
C("maven-cache", "Maven local repository", G_PKG, 2, "Maven's local repo of every Java dependency you have pulled.",
  "Maven re-downloads dependencies, so the first build after is slow.", P(".m2/repository"))
C("ruby-gems-cache", "Ruby gem and Bundler cache", G_PKG, 1, "Cached Ruby gem metadata and Bundler downloads.",
  "Bundler refetches on the next install.", P(".gem/specs", ".bundle/cache"))
C("jvm-misc-caches", "Other package caches (Composer, NuGet, sbt, Coursier)", G_PKG, 1,
  "Package caches for PHP Composer, .NET NuGet and Scala sbt, Ivy and Coursier.", "Each tool refetches on the next install.",
  P(".composer/cache", "Library/Caches/composer", ".nuget/packages", ".sbt/boot", ".ivy2/cache", ".cache/coursier"))

# ---------------------------------------------------------------- AI and agent tools
C("claude-vm", "Claude Code agent VM disk", G_AI, 2, "A full Linux virtual-machine disk image that Claude's agent SDK runs in.",
  "Claude rebuilds it on the next agent run (slow first launch, then fine).",
  P("Library/Application Support/Claude/vm_bundles/claudevm.bundle", app=("claude",)))
C("opencode-snapshots", "opencode session snapshots", G_AI, 1, "Full file-system snapshots per opencode session, for rollback.",
  "Recreated as new sessions run.", P(".local/share/opencode/snapshot", ".cache/opencode", app=("opencode",)))
C("codex-archived", "Codex archived sessions and logs", G_AI, 1,
  "Old Codex CLI session archives, runtimes and a large logs SQLite.", "Codex writes new sessions and logs as you use it.",
  P(".codex/archived_sessions", ".codex/logs_2.sqlite", ".codex/logs_2.sqlite-wal", ".cache/codex-runtimes",
    app=("codex",)))
C("agent-cli-versions", "Old agent-CLI versions (Claude, Cursor)", G_AI, 1,
  "Superseded versions of the Claude and Cursor command-line agents. The newest of each stays.",
  "The current version stays; the old ones are dead weight.", F("agent_versions"))
C("ollama-models", "Ollama local models", G_AI, 2, "Local LLMs you downloaded, often several GB each.",
  "`ollama pull <model>` downloads any you want back.", P(".ollama/models", app=("ollama",)))
C("ml-model-caches", "ML model caches (Hugging Face, PyTorch, TensorFlow, W&B)", G_AI, 2,
  "Downloaded model weights and datasets, frequently the biggest hidden folder on an ML machine.",
  "Frameworks download weights again on next use.",
  P(".cache/huggingface", ".cache/torch", ".cache/tensorflow", ".cache/wandb", ".lmstudio/models"))
C("copilot-cache", "GitHub Copilot cache", G_AI, 1, "GitHub Copilot's downloaded package cache.", "Copilot refetches as needed.",
  P(".copilot/pkg", "Library/Caches/copilot"))

# ---------------------------------------------------------------- Xcode and Apple developer (Archives are in none)
C("xcode-derived", "Xcode DerivedData (untouched 2+ days)", G_XCODE, 1, "Xcode build artifacts.", "Regenerates on the next build.",
  E("xcode", "xcode-derived"))
C("xcode-device-support", "Xcode device support files", G_XCODE, 1,
  "Per-OS-version symbol caches Xcode builds when you attach a device.",
  "Rebuilt the next time you connect a device on that OS version.",
  P("Library/Developer/Xcode/iOS DeviceSupport", "Library/Developer/Xcode/watchOS DeviceSupport",
    "Library/Developer/Xcode/tvOS DeviceSupport", app=("xcode", "xcodebuild")))
C("xcode-simulators", "iOS Simulators", G_XCODE, 2, "Snapshots of simulated iPhones and iPads. Often unused.",
  "Recreate them in Xcode, Settings, Platforms.", P("Library/Developer/CoreSimulator/Devices", app=("simulator",)))
C("quicklook-thumbnails", "QuickLook thumbnail cache", G_XCODE, 1, "macOS's cached file-preview thumbnails.",
  "Rebuilt automatically as you browse files.", P("Library/Caches/com.apple.QuickLook.thumbnailcache"))

# ---------------------------------------------------------------- browsers (each cache held only while its browser is open)
C("browser-caches", "Browser caches (Chrome, Dia, Brave, Edge, Firefox, Arc)", G_WEB, 1,
  "Chromium and Firefox web caches. Distinct from your bookmarks, history and logins.", "Refills as you browse.",
  E("apps", "chrome-cache"), E("apps", "dia-cache"),
  P("Library/Caches/BraveSoftware", app=("brave browser",)), P("Library/Caches/com.apple.Safari", app=("safari",)),
  P("Library/Caches/Microsoft Edge", app=("microsoft edge",)), P("Library/Caches/Firefox", app=("firefox",)),
  P("Library/Caches/Chromium", app=("chromium",)), P("Library/Caches/company.thebrowser.Browser", app=("arc",)),
  P("Library/Caches/Comet", app=("comet",)))

# ---------------------------------------------------------------- desktop-app caches
C("descript-partitions", "Descript Electron partitions", G_APPS, 2, "Descript embeds a full Chromium per editor partition.",
  "Rebuilds on the next launch.", P("Library/Application Support/Descript/Partitions", app=("descript",)))
C("electron-app-caches", "Electron app caches (Notion, Slack, Discord, Stremio)", G_APPS, 2,
  "Electron apps each ship a Chromium and cache the web.", "All rebuild on the next app launch.",
  P("Library/Application Support/Notion/Partitions", app=("notion",)),
  P("Library/Application Support/Slack/Cache", "Library/Application Support/Slack/Service Worker", app=("slack",)),
  P("Library/Application Support/discord/Cache", app=("discord",)),
  P("Library/Application Support/stremio-server/stremio-cache", app=("stremio", "stremio-runtime")))
C("code-editor-caches", "Code editor caches (VS Code, Cursor, Zed, JetBrains)", G_APPS, 2,
  "Editor caches and logs for VS Code, Cursor, Zed and JetBrains IDEs.", "Each editor rebuilds its cache on the next launch.",
  P("Library/Caches/com.microsoft.VSCode", app=("code", "visual studio code")), P("Library/Caches/Cursor", app=("cursor",)),
  P("Library/Caches/dev.zed.Zed", "Library/Caches/Zed", app=("zed",)),
  P("Library/Caches/JetBrains", "Library/Logs/JetBrains",
    app=("idea", "pycharm", "webstorm", "goland", "clion", "phpstorm", "rubymine", "datagrip", "rider", "jetbrains")))
C("creative-app-caches", "Creative app caches (Adobe, Figma, Sketch, DaVinci)", G_APPS, 2,
  "Media and render caches for Adobe apps, Figma, Sketch and DaVinci Resolve.", "Each app rebuilds its cache as you work.",
  P("Library/Caches/Adobe", "Library/Caches/com.adobe.PremierePro", app=("adobe", "adobe premiere pro")),
  P("Library/Caches/com.figma.Desktop", app=("figma",)), P("Library/Caches/com.bohemiancoding.sketch3", app=("sketch",)),
  P("Library/Caches/com.blackmagic-design.DaVinciResolve", app=("davinci resolve", "resolve")))
C("api-tool-caches", "API and DB tool caches (Postman, Insomnia, TablePlus)", G_APPS, 2,
  "Caches for Postman, Insomnia, TablePlus, Sequel Ace and Proxyman.", "Each app rebuilds its cache on the next launch.",
  P("Library/Caches/com.postmanlabs.mac", app=("postman",)), P("Library/Caches/com.konghq.insomnia", app=("insomnia",)),
  P("Library/Caches/com.tinyapp.TablePlus", app=("tableplus",)),
  P("Library/Caches/com.sequel-ace.sequel-ace", app=("sequel ace",)),
  P("Library/Caches/com.proxyman.NSProxy", app=("proxyman",)))

# ---------------------------------------------------------------- containers and DevOps
C("docker-cache", "Docker build cache", G_OPS, 2, "Docker BuildKit and buildx layer cache.",
  "Docker rebuilds layers on the next build. (`docker system prune` does more.)", P(".docker/buildx/cache", app=("docker",)))
C("devops-caches", "DevOps tool caches (Terraform, Bazel, SonarLint)", G_OPS, 1,
  "Provider, plugin and analysis caches for Terraform, Bazel and SonarLint.", "Each tool refetches on the next run.",
  P(".cache/terraform", ".terraform.d/plugin-cache", ".cache/bazel", ".sonar"))
C("playwright-cache", "Playwright and Puppeteer browser binaries", G_OPS, 1,
  "Headless Chromium, Firefox and WebKit downloaded by Playwright, Puppeteer and Electron tooling.",
  "Downloaded again when you next install those dependencies.",
  P("Library/Caches/ms-playwright", "Library/Caches/ms-playwright-go", ".cache/puppeteer", ".cache/electron"))
C("homebrew-cache", "Homebrew download cache", G_OPS, 1, "Bottles and source tarballs Homebrew downloaded during installs.",
  "Homebrew downloads them again if it ever needs them.", P("Library/Caches/Homebrew", app=("brew",)))

# ---------------------------------------------------------------- project build artifacts (.next is the engine tier's entry)
C("node-modules", "node_modules across all projects", G_BUILD, 1, "400 to 1100 MB per project. Git worktrees duplicate them.",
  "Run `pnpm install` or `npm install` per project to restore.", S(["node_modules"], WALK_ROOTS))
C("project-build-artifacts", "Project build artifacts (.next, dist, target, .venv)", G_BUILD, 2,
  "Compiled output: Next.js .next, Vite dist, Rust target, Python .venv, across every project.",
  "Rebuilt on the next `build` or `dev` run in each project.",
  E("engine", "next-build"), S(["dist", "target", ".venv", ".turbo"], BUILD_ROOTS))

# ---------------------------------------------------------------- system and misc
C("user-logs", "User logs (Creative Cloud, Adobe, Claude, NGL)", G_SYS, 1,
  "App debug logs you almost never read. Only files not modified for 7 days; never the folder.",
  "Apps write new logs as needed.", F("user_logs"))
C("diagnostic-reports", "Crash and diagnostic reports", G_SYS, 1, "macOS crash reports and spin and hang diagnostics.",
  "macOS writes new ones only when something crashes.", P("Library/Logs/DiagnosticReports", contents=True))
C("incomplete-downloads", "Incomplete and interrupted downloads", G_SYS, 1, "Partially downloaded files abandoned by the browser.",
  "Nothing to regenerate: these are dead transfers.",
  P("Downloads/*.download", "Downloads/*.crdownload", "Downloads/*.part"))
C("saved-app-state", "Saved application state", G_SYS, 1,
  "Per-app window snapshots macOS keeps to reopen apps where you left off.",
  "Apps reopen with default windows; rebuilt on the next quit.", P("Library/Saved Application State", contents=True))
C("trash", "Empty Trash", G_SYS, 1, "The Trash itself.", "Nothing.", P(".Trash", contents=True))

# ---------------------------------------------------------------- the two script tiers
C("old-renders", "Superseded render versions", G_PIPE, 3,
  "Older versions of renders in projects that already have an approved final. prune_renders.sh keeps the newest of each.",
  "Not rebuildable cheaply: re-render from the project.", E("old-renders", "old-renders"))
C("delivered-shorts", "Delivered shorts' cut files", G_PIPE, 2,
  "Intermediate cut files of shorts that are delivered. deliver_cleanup.py moves the cut key with the cut.",
  "Regenerable from the take.", E("delivered-shorts", "delivered-shorts"))

BY_ID = {c["id"]: c for c in CATEGORIES}


# ---------------------------------------------------------------- one scan
class Ctx:
    """Shared by the category scans of one run: one lsof, one process list, each tier function called once, one folder
    walk. Everything is read only."""

    def __init__(self, ids):
        self.pool = ThreadPoolExecutor(8)                       # sizes; the categories run on their own pool
        self._orig_open = tiers.open_files
        need = any(BY_ID[i]["method"] != "script" for i in ids)
        self._rows = ThreadPoolExecutor(1).submit(self._orig_open) if need else None
        self._held, self._node, self._names = None, None, None
        self._tier_rows, self._walk, self._lock = {}, None, threading.Lock()
        self.ids = ids

    def open_rows(self):
        return self._rows.result() if self._rows else self._orig_open()

    def held(self):
        with self._lock:
            if self._held is None:
                self._held = tiers.Held(self.open_rows(), tiers.held_prefixes())
            return self._held

    def node_rows(self):
        """Only the Node, Bun and Next working directories: what tiers.node_project_user looks at."""
        with self._lock:
            if self._node is None:
                rows = self.open_rows()
                self._node = None if rows is None else [r for r in rows if r[1] == "cwd" and r[0].startswith(
                    ("node", "next", "bun"))]
            return self._node

    def prefetch(self):
        """Starts the tier functions the selected categories use, and the folder walk, all at once: they only read, and the
        slow ones (package caches, the render scripts) would otherwise run one after the other."""
        need = {p["tier"] for i in self.ids for p in BY_ID[i]["parts"] if p["k"] == "entry"}
        ex = ThreadPoolExecutor(8)
        self._tier_rows = {t: ex.submit(tiers.TIERS[t][2]) for t in need}
        if any(p["k"] == "walk" for i in self.ids for p in BY_ID[i]["parts"]):
            self._walk = ex.submit(walk_roots)
        ex.shutdown(wait=False)

    def entries(self, tier):
        return self._tier_rows[tier].result()

    def running(self, needles):
        """The first of needles that matches a running process: its name, or its name followed by a space."""
        with self._lock:
            if self._names is None:
                out = subprocess.run(["ps", "-axco", "comm="], capture_output=True, text=True, errors="replace").stdout
                self._names = {n.strip().lower() for n in out.splitlines()}
        return next((n for n in needles if n in self._names or any(x.startswith(n + " ") for x in self._names)), None)

    def sizes(self, paths):
        return list(self.pool.map(lambda p: tiers.size(Path(p)), paths))

    def found(self):
        """Every node_modules, dist, target, .venv and .turbo under the walk roots, pruned at the first hit."""
        return self._walk.result()


def walk_roots():
    out, seen = [], set()
    home = tiers.HOME
    try:
        top = {e.name for e in os.scandir(home) if e.is_dir(follow_symlinks=False)}
    except OSError:
        return out
    for root in WALK_ROOTS:                           # exact names: on a case-insensitive disk Code and code are one folder
        if root not in top:
            continue
        r = home / root
        key = (r.stat().st_dev, r.stat().st_ino)
        if key in seen:
            continue
        seen.add(key)
        stack = [(str(r), 0)]
        while stack:
            d, depth = stack.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if not e.is_dir(follow_symlinks=False) or e.name in WALK_SKIP:
                            continue
                        if e.name in WALK_NAMES:
                            need = WALK_NEEDS.get(e.name)
                            if not need or any(os.path.exists(os.path.join(d, n)) for n in need):
                                out.append((root, e.path, e.name))
                        elif depth < WALK_DEPTH:
                            stack.append((e.path, depth + 1))
            except OSError:
                continue
    return out


def check(path, ctx, node=False, ignore=()):
    """Why a path must stay (rule 1, rule 2), or None. A symlink is never a target."""
    why = tiers.refusal(path)
    if not why and node:
        why = tiers.node_project_user(Path(path), ctx.node_rows())
    return why or ctx.held().who(os.path.realpath(path), ignore)


def scan_paths(part, ctx, targets, skipped):
    home = str(tiers.HOME)
    for pat in part["paths"]:
        full = pat if pat.startswith("/") else f"{home}/{pat}"
        for p in sorted(globmod.glob(full)) if "*" in full else [full]:
            if not os.path.lexists(p) or (os.path.islink(p) and not part["contents"]):
                continue
            hit = ctx.running(part["app"]) if part["app"] else None
            if hit:
                skipped.append({"path": p, "why": f"{hit} is open, quit it first"})
                continue
            if part["contents"]:
                try:
                    kids = sorted(os.scandir(p), key=lambda e: e.name)
                except OSError:
                    continue
                for kid in kids:
                    add(kid.path, ctx, targets, skipped, show=p, link_ok=True)
            else:
                add(p, ctx, targets, skipped)


def add(path, ctx, targets, skipped, show=None, node=False, link_ok=False):
    if os.path.islink(path) and not link_ok:
        return
    why = check(path, ctx, node)
    if why:
        skipped.append({"path": path, "why": why})
    else:
        targets.append({"path": path, "show": show or path, "bytes": None})


def scan_entry(part, ctx, targets, skipped):
    for e in ctx.entries(part["tier"]):
        if e["id"] != part["id"]:
            continue
        if e["skip"]:
            for p in e["paths"] or [e["label"]]:
                skipped.append({"path": str(p), "why": e["skip"]})
        elif part["tier"] in tiers.SCRIPT_TIERS:
            targets.append({"path": e["label"], "show": e["label"], "bytes": e["bytes"], "script": part["tier"],
                            "measured": e["measured"]})
        elif e["cmd"]:
            if not shutil.which(e["cmd"][0]):
                skipped.append({"path": e["label"], "why": f"{e['cmd'][0]} is not installed"})
            elif e["measured"]:
                targets.append({"path": e["measured"][0], "show": e["measured"][0], "bytes": e["bytes"],
                                "cmd": e["cmd"], "measure": e["measured"]})
        else:
            for p in e["paths"]:
                add(str(p), ctx, targets, skipped, node=part["id"] == "next-build")


def scan_walk(part, ctx, targets, skipped):
    for root, path, name in ctx.found():
        if root in part["roots"] and name in part["names"]:
            add(path, ctx, targets, skipped, node=True)


def scan_find(part, ctx, targets, skipped):
    home = tiers.HOME
    if part["name"] == "agent_versions":
        for d in (home / ".local/share/claude/versions", home / ".local/share/cursor-agent/versions"):
            try:
                kids = sorted(os.scandir(d), key=lambda e: (e.stat(follow_symlinks=False).st_mtime, e.name))
            except OSError:
                continue
            for kid in kids[:-1]:                     # the newest stays
                add(kid.path, ctx, targets, skipped)
        return
    logs, cutoff = home / "Library/Logs", time.time() - LOG_AGE
    for root, dirs, files in os.walk(logs):
        if root == str(logs):
            dirs[:] = [d for d in dirs if d not in ("DiagnosticReports", "JetBrains")]
        for f in files:
            fp = os.path.join(root, f)
            try:
                st = os.lstat(fp)
            except OSError:
                continue
            if st.st_mtime >= cutoff or tiers.refusal(fp):          # the protected logs are left out without a word
                continue
            why = ctx.held().who(os.path.realpath(fp))
            if why:
                skipped.append({"path": fp, "why": why})
            else:
                top = logs / os.path.relpath(fp, logs).split(os.sep)[0]
                targets.append({"path": fp, "show": str(top), "bytes": st.st_blocks * 512})


def scan_category(cat, ctx, approved):
    targets, skipped = [], []
    try:
        for part in cat["parts"]:
            {"entry": scan_entry, "paths": scan_paths, "walk": scan_walk, "find": scan_find}[part["k"]](
                part, ctx, targets, skipped)
        todo = [t for t in targets if t["bytes"] is None]
        for t, n in zip(todo, ctx.sizes([t["path"] for t in todo])):
            t["bytes"] = n
        error = None
    except Exception as err:                                  # one broken category must not hide the others
        targets, error = [], f"scan failed: {type(err).__name__}: {err}"
    reasons = list(dict.fromkeys(s["why"] for s in skipped))
    blocked = error or (None if targets or not skipped else "; ".join(reasons[:3]))
    return {"id": cat["id"], "label": cat["label"], "group": cat["group"], "risk": cat["risk"],
            "one_click": cat["one_click"], "method": cat["method"], "why": cat["why"], "regenerates": cat["regenerates"],
            "size_bytes": sum(t["bytes"] for t in targets),
            "paths": list(dict.fromkeys(t["show"] for t in targets)), "blocked": blocked, "skipped": skipped,
            "unattended_tier": cat["tier"], "approved": bool(cat["tier"] and cat["tier"] in approved),
            "_targets": targets}


def scan(ids=None, approved=()) -> list[dict]:
    """The scan of the given category ids (all when None). Each result has a private `_targets` list for clean()."""
    ids = list(ids or BY_ID)
    unknown = [i for i in ids if i not in BY_ID]
    if unknown:
        raise KeyError(f"unknown category: {', '.join(unknown)}")
    tiers.clear_caches()
    ctx = Ctx(ids)
    real = tiers.open_files
    tiers.open_files = ctx.open_rows               # t_engine looks at open files for .next: share the one listing
    try:
        ctx.prefetch()
        with ThreadPoolExecutor(8) as ex:
            return list(ex.map(lambda i: scan_category(BY_ID[i], ctx, approved), ids))
    finally:
        tiers.open_files = real
        ctx.pool.shutdown(wait=False)


def public(result: dict) -> dict:
    return {k: v for k, v in result.items() if not k.startswith("_")}


# ---------------------------------------------------------------- cleaning (the app's button: one run, nothing approved)
def trash_move(path: str) -> None:
    """Into ~/.Trash, never rm. A name already there gets a numeric suffix."""
    trash = tiers.HOME / ".Trash"
    trash.mkdir(exist_ok=True)
    name = os.path.basename(path)
    dest, n = trash / name, 1
    while os.path.lexists(dest):
        n += 1
        dest = trash / (f"{name} {n}")
    os.rename(path, dest)


def remove(path: str, method: str) -> None:
    try:
        if os.path.islink(path):
            os.unlink(path)
        elif method == "trash":
            trash_move(path)
        elif os.path.isdir(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)
    except FileNotFoundError:
        pass


def run_target(cat, t, row):
    """Do one target. Returns bytes removed from where they were."""
    if "script" in t:
        entries = tiers.TIERS[t["script"]][2](run=True)
        bad = next((e["skip"] for e in entries if e["skip"] and "failed" in e["skip"]), None)
        if bad:
            raise RuntimeError(bad)
        return t["bytes"]
    if "cmd" in t:
        r = subprocess.run(t["cmd"], capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise RuntimeError(f"{' '.join(t['cmd'])} failed (rc {r.returncode}): {r.stderr.strip()[:200]}")
        return max(t["bytes"] - sum(tiers.size(Path(m)) for m in t["measure"]), 0)
    why = tiers.refusal(t["path"])                    # asked again at the moment of deleting
    if why:
        row["skipped"].append({"path": t["path"], "why": why})
        return 0
    remove(t["path"], cat["method"])
    if cat["method"] == "trash":
        row["trashed_bytes"] += t["bytes"]
    return t["bytes"]


def script_guard(t, held):
    """A script tool does its own deleting, so every path it listed in its dry run is judged first."""
    for m in t["measured"]:
        why = tiers.refusal(m) or held.who(os.path.realpath(m))
        if why:
            return f"not run: {m} is {why}"
    return None


def manual_clean(ids, dry_run=False, approved=()) -> dict:
    """One run of the app's button. Unknown ids come back as an error row. "Empty Trash" runs first, so what this run moves
    into the Trash stays recoverable."""
    known = [i for i in dict.fromkeys(ids) if i in BY_ID]
    results = {r["id"]: r for r in scan(known, approved)} if known else {}
    order = sorted(dict.fromkeys(ids), key=lambda i: i != "trash")
    per, total, held = [], 0, []
    for i in order:
        row = {"id": i, "recovered_bytes": 0, "error": None, "skipped": [], "trashed_bytes": 0}
        per.append(row)
        if i not in results:
            row["error"] = "unknown category"
            continue
        res, cat = results[i], BY_ID[i]
        row["skipped"] = list(res["skipped"])
        if res["blocked"]:
            row["error"] = res["blocked"]
        elif dry_run:
            row["recovered_bytes"] = res["size_bytes"]
        else:
            errors = []
            for t in res["_targets"]:
                try:
                    if "script" in t and not held:
                        held.append(tiers.Held(tiers.open_files(), tiers.held_prefixes()))
                    if "script" in t and (why := script_guard(t, held[0])):
                        row["skipped"].append({"path": t["path"], "why": why})
                        continue
                    row["recovered_bytes"] += run_target(cat, t, row)
                except Exception as err:
                    errors.append(f"{t['path']}: {err}")
            row["error"] = "; ".join(errors[:3]) + (f" (+{len(errors) - 3} more)" if len(errors) > 3 else "") or None
        total += row["recovered_bytes"]
    return {"dry_run": dry_run, "recovered_bytes": total, "per_category": per}


# ---------------------------------------------------------------- veto (what the Pipeline tab asks before trash or offload)
KEEP_NAMES = {"FINAL.mp4": "the approved final cut", "person.webm": "the person cut-out the pipeline reuses"}


def pipeline_rule(path: str) -> str | None:
    name = os.path.basename(path)
    if name in KEEP_NAMES:
        return f"{name} is {KEEP_NAMES[name]}"
    home = os.path.realpath(tiers.HOME)
    cur = os.path.dirname(tiers.normal(path))
    while cur and cur != home and len(cur) > len(home):
        if os.path.exists(os.path.join(cur, ".regression-keep")):
            return f"{cur} holds a .regression-keep marker (a regression set)"
        cur = os.path.dirname(cur)
    return None


def veto(paths: list[str]) -> list[dict]:
    """The paths a clean must not touch, with why: rule 1, the Pipeline rules, then open files (one lsof). When lsof
    tells nothing, every path is held: a delete never goes ahead on a guess. /private/tmp is allowed here on top of the
    home and temp folders: the Pipeline tab's "Render temp folders" rule clears Rik's own items there (his exception of
    24 Oct 2026), and the app only offers items he owns."""
    if not paths:
        return []
    tiers.clear_caches()
    held = tiers.Held(tiers.open_files(), tiers.held_prefixes())
    roots = [tiers.HOME, tiers.user_tmp(), "/private/tmp"]
    out = []
    for raw in paths:
        p = os.path.expanduser(raw)
        why = tiers.refusal(p, roots=roots) or pipeline_rule(p) or held.who(os.path.realpath(p))
        if why:
            out.append({"path": raw, "why": why})
    return out
