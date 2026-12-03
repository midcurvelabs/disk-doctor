#!/usr/bin/env python3
"""Tests for the memory half of the machine guard.  python3 -B tests/test_guard.py

Everything runs against a throwaway state folder, config (no approved tiers, no approved stop kinds), render queue and
TMPDIR, with notifications off. The TMPDIR matters: the queue's disk preflight deletes old engine folders in it, and
RENDER_QUEUE_PRUNE_ROOT matters because the same preflight deletes old render caches. stop() is only ever handed the
rows of dummy processes started here.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

GUARD = Path(__file__).resolve().parents[1]
BOX = Path(tempfile.mkdtemp(prefix="guard-test-"))
for name in ("state", "queue", "tmp", "prune"):
    (BOX / name).mkdir()
CFG = json.loads((GUARD / "config.json").read_text())
CFG.update(approved_tiers=[], approved_stop_kinds=[])
(BOX / "config.json").write_text(json.dumps(CFG))
os.environ.update(DISK_GUARD_STATE=str(BOX / "state"), DISK_GUARD_CONFIG=str(BOX / "config.json"),
                  DISK_GUARD_NO_NOTIFY="1", PYTHONDONTWRITEBYTECODE="1")
sys.path.insert(0, str(GUARD))
sys.dont_write_bytecode = True

import guard  # noqa: E402
import machine  # noqa: E402

QUIET = {"DISK_GUARD_FAKE_SWAP_GB": "5", "DISK_GUARD_FAKE_PRESSURE": "1", "DISK_GUARD_FAKE_FREE_GB": "40"}
FULL = {**QUIET, "DISK_GUARD_FAKE_SWAP_GB": "14.2"}
QUEUE_ENV = {"RENDER_QUEUE_DIR": str(BOX / "queue"), "RENDER_QUEUE_HISTORY": str(BOX / "history.jsonl"),
             "RENDER_QUEUE_PRUNE_ROOT": str(BOX / "prune"), "RENDER_QUEUE_MIN_FREE_GB": "0", "RENDER_QUEUE_SETTLE": "0",
             "RENDER_QUEUE_POLL": "1", "RENDER_QUEUE_NO_NOTIFY": "1", "TMPDIR": str(BOX / "tmp")}


def run(*args, extra=None, stdin=None):
    env = {k: v for k, v in os.environ.items() if k != "RENDER_QUEUE_HELD"}
    env.update(QUIET)
    env.update(extra or {})
    return subprocess.run([sys.executable, "-B", str(GUARD / "guard.py"), *args], capture_output=True, text=True,
                          env=env, input=stdin, timeout=60)


HEAVY = [
    "ffmpeg -i in.mov -c:v libx264 out.mp4",
    "cd /x && /opt/homebrew/bin/ffmpeg -y -i a.mp4 b.mp4 2>&1 | tail -5",
    'for f in *.mov; do ffmpeg -i "$f" "${f%.mov}.mp4"; done',
    "echo start\nbash render_slot.sh x",
    "RENDER_QUEUE_MAX_LOAD=999 bash ~/rik/clip-desk/render_queue.sh run 'rikgpt|1|reel render' -- bash x.sh",
    "npx -y hyperframes@0.6.2 render --output out.mp4",
    "npx remotion render Main out.mp4",
    "node node_modules/hyperframes/dist/cli.js render",
    "bash -lc 'cd app && npm run build'",
    "python3 tools/batch_render.py --only 3",
    "./make_reel.sh 12",
    "caffeinate -is timeout 600 xcodebuild -scheme App build",
    "npx next build",
    "out=$(ffmpeg -i a.mp4 -f null - 2>&1)",
    "bash render_queue.sh hold 'x|y|cut' --pid 1",
    "cargo build --release",
    "cd src-tauri && cargo check",
    "cargo tauri dev",
    "npm run tauri -- build",
    "bunx tauri build",
]
SERVER = [
    "npm run dev -- --port 3052",
    "npx hyperframes preview --port 3031",
    "cd x; pnpm dev",
    "bun run studio",
    "next dev -p 4600 > server.out 2>&1 &",
    "npx vite",
    "wrangler pages dev dist",
    "npm --prefix app run dev",
]
LIGHT = [
    "grep -rn ffmpeg tools/",
    "cat render_slot.sh",
    "git log -- clip-desk/render_queue.sh",
    'echo "next dev"',
    "ffprobe -v error -show_streams a.mov",
    "ffmpeg -version",
    "ffmpeg -ss 3 -i a.mp4 -frames:v 1 f.png",
    "ffmpeg -i a.mp4 -vn -ac 1 a.wav",
    "ffmpeg -i a.mp4 -t 5 -c copy b.mp4",
    "bash render_queue.sh status",
    "bash render_queue.sh run 'x|colab matte|vm' --class remote -- python3 colab_matte.py",
    "bash -n make_reel.sh",
    # the shape that tripped the no-poll hook on 26 Nov: words inside a heredoc script
    "cd g\npython3 - <<'EOF'\ns = 'ffmpeg -i x; render_queue.sh run; next build'\nsamples = {}\nEOF\necho done",
    "cat > notes.md <<EOF\nnpm run build\nffmpeg -i a b\nEOF",
    "npm install && npm test",
    "ls -la # then ffmpeg -i a b",
    "git commit -m 'fix: next build; ffmpeg -i x y'",
    "pgrep -fl ffmpeg",
    "brew info ffmpeg",
    "which remotion hyperframes",
    "npx hyperframes lint",
    "python3 -c 'print(\"ffmpeg -i a b\")'",
    "python3 ~/g/guard.py heavy 'x|y|z' -- ffmpeg -i a b",
    "open 'unbalanced",
    "cargo --version && cargo fmt",
    "npm run tauri -- info",
]


class Matching(unittest.TestCase):
    def check(self, commands, want):
        for cmd in commands:
            with self.subTest(cmd=cmd):
                try:
                    hit = guard.heavy_command(cmd)
                except ValueError:             # unbalanced quotes: the hook fails open
                    hit = None
                self.assertEqual(hit and hit[0], want, f"{cmd!r} gave {hit}")

    def test_heavy(self):
        self.check(HEAVY, "heavy")

    def test_server(self):
        self.check(SERVER, "server")

    def test_light(self):
        self.check(LIGHT, None)


class Admission(unittest.TestCase):
    def test_allowed(self):
        r = run("can-start", "heavy")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(r.stdout.startswith("OK:"), r.stdout)

    def test_refused_on_swap_in_one_line_that_says_what_to_stop(self):
        r = run("can-start", "heavy", extra=FULL)
        self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)
        self.assertIn(f"swap 14.2 GB (limit {CFG['swap_limit_gb']})", r.stdout)
        self.assertIn("Stop first:", r.stdout)

    def test_refused_on_pressure_and_on_disk(self):
        # Since 26 Nov 2026 only critical pressure (4) refuses; a warning (2) is normal on this Mac.
        self.assertEqual(run("can-start", "server", extra={**QUIET, "DISK_GUARD_FAKE_PRESSURE": "2"}).returncode, 0)
        self.assertIn("memory pressure critical",
                      run("can-start", "server", extra={**QUIET, "DISK_GUARD_FAKE_PRESSURE": "4"}).stdout)
        self.assertIn("disk free (limit 8)",
                      run("can-start", "heavy", "--quick", extra={**QUIET, "DISK_GUARD_FAKE_FREE_GB": "3"}).stdout)


class Pressure(unittest.TestCase):
    def settle(self, *levels):
        feed = [{"pressure": n} for n in levels]
        real, machine.quick = machine.quick, lambda: feed.pop(0)
        try:
            return machine.settled(machine.quick(), 2, pause=0)["pressure"]
        finally:
            machine.quick = real

    def test_a_blip_does_not_count(self):
        self.assertEqual(self.settle(2, 1), 1)
        self.assertEqual(self.settle(2, 2, 1), 1)

    def test_a_warning_that_holds_counts_and_critical_counts_at_once(self):
        self.assertEqual(self.settle(2, 2, 2), 2)
        self.assertEqual(self.settle(4), 4)


class Check(unittest.TestCase):
    """The 2-minute check with one tier "approved". tiers.apply is a stub: nothing is deleted."""

    def test_state_first_then_cleanup_and_cleanup_at_most_every_30_minutes(self):
        import argparse
        from unittest import mock

        import disk_guard
        import tiers
        cfg_path, state, calls = BOX / "check-config.json", BOX / "check-state", []
        cfg_path.write_text(json.dumps({**CFG, "approved_tiers": ["engine"]}))

        def fake_apply(tier, log=print):
            saved = json.loads((state / "status.json").read_text())["mem"]
            calls.append((tier, "sessions" in saved))          # was the memory picture saved before cleaning?

        args = argparse.Namespace(no_notify=True)
        with mock.patch.object(disk_guard, "CONFIG", cfg_path), mock.patch.object(disk_guard, "STATE", state), \
                mock.patch.object(tiers, "apply", fake_apply), mock.patch.object(disk_guard, "log", lambda _m: None), \
                mock.patch.dict(os.environ, {**QUIET, "DISK_GUARD_FAKE_FREE_GB": "10"}):
            disk_guard.cmd_check(args)
            disk_guard.cmd_check(args)                          # 2 minutes later: no second cleanup
            self.assertEqual(calls, [("engine", True)])
            self.assertIn("sessions", json.loads((state / "status.json").read_text())["mem"])
            old = time.time() - 31 * 60
            os.utime(state / "last_clean", (old, old))
            disk_guard.cmd_check(args)
            self.assertEqual(len(calls), 2)
            with mock.patch.dict(os.environ, {"DISK_GUARD_FAKE_FREE_GB": "40"}):
                os.utime(state / "last_clean", (old, old))
                disk_guard.cmd_check(args)                      # enough disk: nothing to clean
            self.assertEqual(len(calls), 2)
        self.assertEqual(len((state / "history.jsonl").read_text().splitlines()), 4)


class Hook(unittest.TestCase):
    def hook(self, tool, tool_input, extra):
        return run("hook", extra=extra, stdin=json.dumps({"tool_name": tool, "tool_input": tool_input}))

    def test_refuses_over_the_limit(self):
        for tool, data in (("Bash", {"command": "ffmpeg -i a.mp4 b.mp4"}),
                           ("mcp__terminal__run_in_terminal", {"command": "npx hyperframes preview"}),
                           ("mcp__Claude_Browser__preview_start", {"name": "yt-thumb-lab"})):
            with self.subTest(tool=tool):
                r = self.hook(tool, data, FULL)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertEqual(len(r.stderr.strip().splitlines()), 1)
                self.assertIn("Stop first:", r.stderr)

    def test_passes_under_the_limit(self):
        self.assertEqual(self.hook("Bash", {"command": "ffmpeg -i a.mp4 b.mp4"}, QUIET).returncode, 0)

    def test_passes_light_commands_and_urls_over_the_limit(self):
        for tool, data in (("Bash", {"command": "ls -la && git status"}),
                           ("mcp__Claude_Browser__preview_start", {"url": "https://example.com"}),
                           ("Read", {"file_path": "/x"})):
            with self.subTest(data=data):
                self.assertEqual(self.hook(tool, data, FULL).returncode, 0)

    def test_fails_open_on_bad_input(self):
        self.assertEqual(run("hook", extra=FULL, stdin="not json").returncode, 0)

    def test_a_refusal_is_logged_for_the_next_calibration(self):
        state = Path(os.environ["DISK_GUARD_STATE"])
        before = (state / "waits.jsonl").read_text().count("hook refused") if (state / "waits.jsonl").exists() else 0
        self.hook("Bash", {"command": "ffmpeg -i a.mp4 b.mp4"}, FULL)
        self.assertEqual((state / "waits.jsonl").read_text().count("hook refused"), before + 1)

    def test_the_retired_guard_ok_comment_no_longer_lets_a_command_through(self):
        r = self.hook("Bash", {"command": "ffmpeg -i a.mp4 b.mp4  # guard-ok: Rik said go"}, FULL)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("guard.py wait-for heavy", r.stderr)
        self.assertIn("guard.py override", r.stderr)


class Lock(unittest.TestCase):
    def test_runs_and_passes_the_exit_code_through(self):
        r = run("heavy", "test|guard|ok", "--", "/bin/sh", "-c", "echo ran; exit 7", extra=QUEUE_ENV)
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)
        self.assertIn("ran", r.stdout)

    def test_refused_over_the_limit_and_the_command_never_runs(self):
        mark = BOX / "must-not-exist"
        r = run("heavy", "test|guard|full", "--no-wait", "--", "/usr/bin/touch", str(mark), extra={**QUEUE_ENV, **FULL})
        self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
        self.assertFalse(mark.exists())
        self.assertIn("memory guard: swap 14.2 GB", r.stderr)
        self.assertEqual(list((BOX / "queue").glob("[!.]*")), [], "the slot must be given back")

    def test_a_queued_job_waits_while_over_the_limit_then_runs_by_itself(self):
        """Straight through render_queue.sh, the way every pipeline calls it, for both local classes."""
        for cls in ("heavy", "motion"):
            with self.subTest(cls=cls):
                swap, mark, err = BOX / f"swap-{cls}", BOX / f"ran-{cls}", BOX / f"wait-{cls}.err"
                swap.write_text("14.2")
                env = {**os.environ, **QUIET, **QUEUE_ENV, "DISK_GUARD_FAKE_SWAP_GB": str(swap),
                       "RENDER_QUEUE_MAX_LOAD": "999"}
                env.pop("RENDER_QUEUE_HELD", None)
                with err.open("w") as fh:
                    job = subprocess.Popen(["/bin/bash", str(guard.QUEUE_SH), "run", f"test|guard|wait {cls}", "--class",
                                            cls, "--", "/usr/bin/touch", str(mark)], env=env, stderr=fh,
                                           stdout=subprocess.DEVNULL)
                try:
                    for _ in range(100):
                        if "waiting, memory guard" in err.read_text():
                            break
                        time.sleep(0.1)
                    self.assertIn(f"waiting, memory guard: swap 14.2 GB (limit {CFG['swap_limit_gb']})",
                                  err.read_text())
                    time.sleep(2.5)                                   # a few more rounds of the queue: still waiting
                    self.assertIsNone(job.poll())
                    self.assertFalse(mark.exists())
                    swap.write_text("5")
                    self.assertEqual(job.wait(timeout=30), 0, err.read_text())
                    self.assertTrue(mark.exists())
                finally:
                    if job.poll() is None:
                        job.kill()
                        job.wait()

    def test_a_broken_guard_never_holds_the_queue(self):
        mark = BOX / "ran-broken"
        bad = BOX / "bad-config.json"
        bad.write_text("not json")
        env = {**os.environ, **QUIET, **QUEUE_ENV, "DISK_GUARD_CONFIG": str(bad)}
        env.pop("RENDER_QUEUE_HELD", None)
        r = subprocess.run(["/bin/bash", str(guard.QUEUE_SH), "run", "test|guard|broken", "--no-wait", "--",
                            "/usr/bin/touch", str(mark)], env={**env, "RENDER_QUEUE_MAX_LOAD": "999"},
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(mark.exists())

    def test_one_heavy_job_at_a_time(self):
        env = {**os.environ, **QUIET, **QUEUE_ENV}
        env.pop("RENDER_QUEUE_HELD", None)
        first = subprocess.Popen([sys.executable, "-B", str(GUARD / "guard.py"), "heavy", "test|guard|first", "--",
                                  "/bin/sleep", "6"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(50):
                if any("state=running" in t.read_text() for t in (BOX / "queue").glob("[!.]*")):
                    break
                time.sleep(0.1)
            r = run("heavy", "test|guard|second", "--no-wait", "--", "/bin/echo", "second ran", extra=QUEUE_ENV)
            self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
            self.assertNotIn("second ran", r.stdout)
        finally:
            first.wait(timeout=30)


class Stop(unittest.TestCase):
    """Dummy web servers stand in for forgotten dev servers."""

    def setUp(self):
        self.dummy = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "127.0.0.1"], cwd=BOX,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            self.ports = machine.ports()[0].get(self.dummy.pid)
            if self.ports:
                break
            time.sleep(0.1)

    def tearDown(self):
        if self.dummy.poll() is None:
            self.dummy.kill()
        self.dummy.wait()

    def mine(self, cfg):
        procs = machine.processes()
        machine.classify(procs)
        rows, _ = machine.candidates(procs, machine.sessions(procs, 30), cfg, {})
        rows = [r for r in rows if self.dummy.pid in r["pids"]]
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["pids"], [self.dummy.pid])
        return rows

    def test_unapproved_kind_is_refused(self):
        rows = self.mine({**CFG, "idle_hours": 0})
        self.assertEqual(rows[0]["kind"], "idle-servers")
        with self.assertRaises(PermissionError):
            machine.stop(rows, "idle-servers", CFG)
        self.assertIsNone(self.dummy.poll())

    def test_protected_port_is_never_stopped(self):
        cfg = {**CFG, "idle_hours": 0, "approved_stop_kinds": ["idle-servers"],
               "protected_ports": {str(min(self.ports)): "test"}}
        rows = self.mine(cfg)
        self.assertEqual((rows[0]["protected"], rows[0]["kind"]), ("test", None))
        forced = [{**rows[0], "protected": None, "kind": "idle-servers"}]     # a stale row must not get through
        self.assertEqual(machine.stop(forced, "idle-servers", cfg, log=lambda _m: None), 0)
        self.assertIsNone(self.dummy.poll())

    def test_not_idle_until_the_guard_has_seen_it_quiet(self):
        self.assertIsNone(self.mine(CFG)[0]["kind"])

    def test_quiet_time_carries_over_when_a_check_takes_longer(self):
        procs = machine.processes()
        machine.classify(procs)
        live = machine.sessions(procs, 30)
        _rows, samples = machine.candidates(procs, live, CFG, {})
        past = 3 * 3600
        old = {k: {**v, "at": v["at"] - past, "quiet_since": v["quiet_since"] - past, "start": v["start"] - 25}
               for k, v in samples.items()}                    # 3 h ago, start estimate 25 s off
        rows, _ = machine.candidates(procs, live, CFG, old)
        row = next(r for r in rows if self.dummy.pid in r["pids"])
        self.assertGreaterEqual(row["quiet_h"], 3.0, row)
        self.assertEqual(row["kind"], "idle-servers")
        reused = {k: {**v, "start": v["start"] - 3600} for k, v in old.items()}   # same pid, another process
        rows, _ = machine.candidates(procs, live, CFG, reused)
        self.assertIsNone(next(r for r in rows if self.dummy.pid in r["pids"])["kind"])

    def test_approved_kind_stops_the_dummy(self):
        cfg = {**CFG, "idle_hours": 0, "approved_stop_kinds": ["idle-servers"]}
        self.assertEqual(machine.stop(self.mine(cfg), "idle-servers", cfg, log=lambda _m: None), 1)
        self.assertIsNotNone(self.dummy.wait(timeout=10))


class ICloudTier(unittest.TestCase):
    """The iCloud Drive cache tier against a fake bird folder; brctl and killall are stubs, nothing real is touched."""

    def setUp(self):
        from unittest import mock
        import tiers
        self.tiers, self.mock = tiers, mock
        self.bird = BOX / "bird"
        for sub in ("acct/Assets", "acct/MMCS"):
            (self.bird / sub).mkdir(parents=True, exist_ok=True)
            (self.bird / sub / "chunk").write_bytes(b"x" * 4096)
        self.patches = [mock.patch.object(tiers, "BIRD", self.bird), mock.patch.object(tiers, "ICLOUD_MIN", 1),
                        mock.patch.object(tiers, "_safe", lambda p: str(p).startswith(str(BOX))),
                        mock.patch.object(tiers, "open_files", lambda: [("bird", "5", str(self.bird / "acct/Assets/chunk"))])]
        for x in self.patches:
            x.start()

    def tearDown(self):
        for x in self.patches:
            x.stop()

    def brctl(self, line):
        def run(cmd, **kw):
            out = line if cmd[0] == "brctl" else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")
        return run

    def test_parses_caught_up_and_syncing(self):
        with self.mock.patch.object(self.tiers.subprocess, "run", self.brctl("<c{1}m foreground {sync:caught-up}>")):
            self.assertIsNone(self.tiers.icloud_synced())
        with self.mock.patch.object(self.tiers.subprocess, "run", self.brctl("<c{1}m foreground {sync:uploading}>")):
            self.assertIn("still syncing", self.tiers.icloud_synced())
        with self.mock.patch.object(self.tiers.subprocess, "run", self.brctl("")):
            self.assertIn("no iCloud Drive containers", self.tiers.icloud_synced())

    def test_left_alone_while_syncing(self):
        with self.mock.patch.object(self.tiers.subprocess, "run", self.brctl("<c sync:uploading>")):
            self.tiers.apply("icloud", log=lambda _m: None)
        self.assertTrue((self.bird / "acct/Assets/chunk").exists())

    def test_cleared_when_caught_up_and_bird_stopped_first(self):
        calls = []
        def run(cmd, **kw):
            calls.append(cmd[0])
            return subprocess.CompletedProcess(cmd, 0, "<c sync:caught-up>" if cmd[0] == "brctl" else "", "")
        with self.mock.patch.object(self.tiers.subprocess, "run", run):
            rows = self.tiers.plan("icloud")
            self.assertFalse(any(r["skip"] for r in rows), rows)   # bird holding a chunk open does not block
            self.tiers.apply("icloud", log=lambda _m: None)
        self.assertIn("/usr/bin/killall", calls)
        self.assertFalse((self.bird / "acct/Assets").exists())
        self.assertFalse((self.bird / "acct/MMCS").exists())


# ---------------------------------------------------------------- one engine (26 Nov 2026): catalog, manual-clean, veto,
# config, stop-pid, queue-prune. Everything runs in a fake home and a fake temp folder inside BOX; no real path is touched.
OLD = time.time() - 10 * 86400
COUNTER = iter(range(1000))


def make(path, size=4096, age=None):
    """A file of `size` bytes (and its folders); age: seconds since it last changed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if age is not None:
        os.utime(path, (time.time() - age, time.time() - age))
    return path


def age_tree(path, age=10 * 86400):
    t = time.time() - age
    for root, dirs, files in os.walk(path, topdown=False):
        for n in [*files, *dirs, ""]:
            os.utime(os.path.join(root, n) if n else root, (t, t))


def real(p):
    return os.path.realpath(p)


class FakeHome(unittest.TestCase):
    """A home and a temp folder of their own; lsof, pgrep and the running-app checks are stubs you set."""

    def setUp(self):
        from unittest import mock
        import catalog
        import disk_guard
        import tiers
        self.tiers, self.catalog, self.mock = tiers, catalog, mock
        n = next(COUNTER)
        self.home, self.tmp = BOX / f"home{n}", BOX / f"faketmp{n}"
        (self.home / "Documents/rik-code/projects").mkdir(parents=True)
        self.tmp.mkdir()
        self.held, self.apps = [("sh", "cwd", "/")], set()       # what lsof says; names of running apps
        code = self.home / "Documents/rik-code"
        for x in (mock.patch.object(tiers, "HOME", self.home), mock.patch.object(tiers, "CODE", code),
                  mock.patch.object(tiers, "ENGINE", code / "projects/video-engine/shorts"),
                  mock.patch.object(tiers, "user_tmp", lambda: self.tmp),
                  mock.patch.object(tiers, "open_files", lambda: self.held),
                  mock.patch.object(tiers, "running", lambda pat: False),
                  mock.patch.object(tiers, "app_open", lambda name: name in self.apps),
                  mock.patch.object(tiers, "commands", lambda: ""),
                  mock.patch.object(catalog.Ctx, "running",
                                    lambda ctx, needles: next((n for n in needles if n in self.apps), None)),
                  mock.patch.object(disk_guard, "LOG", BOX / "fake.log")):
            x.start()
            self.addCleanup(x.stop)
        tiers.clear_caches()

    def clean(self, *ids, dry=False):
        res = self.catalog.manual_clean(list(ids), dry)
        return {r["id"]: r for r in res["per_category"]}


class HardProtections(FakeHome):
    def test_every_hard_protection_is_refused_by_manual_clean_and_listed_by_veto(self):
        h = self.home
        things = {
            "history": h / ".cache/hyperframes/history/p1/state.json",
            "history folder": h / ".cache/hyperframes/history",
            "hyperframes folder": h / "Documents/rik-code/projects/p/.hyperframes/video-state.json",
            "hyperframes folder itself": h / "Documents/rik-code/projects/p/.hyperframes",
            "dmg": h / "Downloads/Tool.dmg", "pkg": h / "Downloads/Tool.pkg",
            "queue history": h / "Library/Logs/render-queue.jsonl", "guard log": h / "Library/Logs/disk-guard.log",
            "state folder": h / ".local/state/disk-guard/status.json",
            "state folder itself": h / ".local/state/disk-guard",
            "env state folder": Path(os.environ["DISK_GUARD_STATE"]),
            "xcode archives": h / "Library/Developer/Xcode/Archives/App.xcarchive/Info.plist",
            "xcode archives folder": h / "Library/Developer/Xcode/Archives",
            "home": h, "documents": h / "Documents", "rik-code": h / "Documents/rik-code",
            "a folder holding history": h / ".cache/hyperframes", "outside home and temp": BOX / "outside-x/file.txt",
        }
        for path in things.values():
            if not path.exists():
                make(path)
        paths = [str(p) for p in things.values()]
        fake = {"id": "fake", "label": "fake", "group": "g", "risk": 1, "why": "", "regenerates": "", "method": "delete",
                "one_click": False, "tier": None, "parts": [self.catalog.P(*paths)]}
        with self.mock.patch.dict(self.catalog.BY_ID, {"fake": fake}):
            row = self.clean("fake")["fake"]
        for name, path in things.items():
            with self.subTest(item=name):
                self.assertTrue(path.exists(), f"{name} was deleted")
                self.assertIn(str(path), [s["path"] for s in row["skipped"]], f"{name} not reported as kept")
        self.assertEqual(row["recovered_bytes"], 0)
        vetoed = {v["path"]: v["why"] for v in self.catalog.veto(paths)}
        for name, path in things.items():
            self.assertIn(str(path), vetoed, f"veto missed {name}")

    def test_veto_allows_private_tmp_and_refuses_other_places(self):
        """The Pipeline tab's render-temp rule works in /private/tmp; anywhere else outside home and temp is refused."""
        hit = {v["path"]: v["why"] for v in self.catalog.veto(["/private/tmp/guard-test-not-there/a.mp4", "/tmp/guard-test-b",
                                                               "/usr/local/guard-test-c", "/Volumes/None/d.mp4"])}
        self.assertEqual(sorted(hit), ["/Volumes/None/d.mp4", "/usr/local/guard-test-c"], hit)

    def test_the_pipeline_rules_are_in_veto(self):
        keep = self.home / "Documents/rik-media/RikGPT/shorts/s1"
        loose = self.home / "Documents/rik-media/RikGPT/shorts/s2"
        marked = make(keep / "regs/clip.mp4")
        (keep / ".regression-keep").write_text("")
        paths = [make(loose / "FINAL.mp4"), make(loose / "person.webm"), marked, make(loose / "edit/take.mov"),
                 make(self.home / "Documents/rik-media/RikGPT/shorts/s3/final.mp4")]
        why = {Path(v["path"]).name + "@" + Path(v["path"]).parent.name: v["why"]
               for v in self.catalog.veto([str(p) for p in paths])}
        self.assertIn("FINAL.mp4@s2", why)
        self.assertIn("person.webm@s2", why)
        self.assertIn(".regression-keep", why["clip.mp4@regs"])
        self.assertNotIn("take.mov@edit", why)
        self.assertNotIn("final.mp4@s3", why)

    def test_veto_keeps_what_a_process_has_open_and_everything_when_lsof_says_nothing(self):
        f = make(self.home / "Documents/rik-media/a.mov")
        g = make(self.home / "Documents/rik-media/b.mov")
        self.held = [("ffmpeg", "5", real(f))]
        self.assertEqual([(Path(v["path"]).name, v["why"]) for v in self.catalog.veto([str(f), str(g)])],
                         [("a.mov", "ffmpeg has it open")])
        self.held = None
        self.assertEqual({v["why"] for v in self.catalog.veto([str(f), str(g)])}, {"could not check open files"})


class Categories(FakeHome):
    def test_the_list_is_the_42_ported_plus_the_two_script_tiers_and_one_click_is_rebuildable_caches_only(self):
        cats = {c["id"]: c for c in self.catalog.CATEGORIES}
        self.assertEqual(len(cats), 44)
        self.assertEqual(len(cats), len(self.catalog.CATEGORIES), "ids must be unique")
        for cid in ("node-modules", "trash", "codex-archived", "xcode-simulators", "ollama-models", "ml-model-caches",
                    "old-renders", "delivered-shorts", "claude-vm", "project-build-artifacts"):
            self.assertFalse(cats[cid]["one_click"], cid)
        for c in cats.values():
            if c["risk"] > 1:
                self.assertFalse(c["one_click"], c["id"])
        self.assertTrue(all(cats[c]["one_click"] for c in ("npm-cache", "pip-cache", "xcode-derived", "browser-caches")))
        self.assertEqual((cats["old-renders"]["method"], cats["old-renders"]["risk"]), ("script", 3))
        self.assertEqual((cats["delivered-shorts"]["method"], cats["delivered-shorts"]["risk"]), ("script", 2))
        self.assertEqual(cats["node-modules"]["method"], "trash")
        self.assertEqual(cats["npm-cache"]["method"], "tool")
        self.assertEqual({c["unattended_tier"] if "unattended_tier" in c else c["tier"] for c in cats.values()
                          if c["tier"]}, {"packages", "engine", "xcode", "apps", "old-renders", "delivered-shorts"})
        self.assertFalse(any("Xcode/Archives" in p for c in cats.values() for part in c["parts"]
                             for p in part.get("paths", ())), "rule 7")

    def test_every_category_built_from_a_tier_entry_names_an_entry_that_exists(self):
        seen = {}
        for tier in ("engine", "packages", "xcode", "apps"):
            seen.update({e["id"]: tier for e in self.tiers.TIERS[tier][2]()})
        for c in self.catalog.CATEGORIES:
            for part in c["parts"]:
                if part["k"] == "entry" and part["tier"] not in self.tiers.SCRIPT_TIERS:
                    self.assertEqual(seen.get(part["id"]), part["tier"], f"{c['id']} -> {part['id']}")

    def test_unattended_plans_are_unchanged_by_the_entry_ids(self):
        h, tmp, code = self.home, self.tmp, self.home / "Documents/rik-code"
        make(code / "projects/video-engine/shorts/video-editor/.bundle-cache/a")
        old = make(tmp / "remotion-webpack-bundle-1/a", age=3 * 86400)
        age_tree(old.parent, 3 * 86400)
        make(tmp / f"hyperframes-extract-cache-{os.getuid()}/x")
        make(code / "projects/web/.next/a", age=5 * 86400)
        age_tree(code / "projects/web/.next", 5 * 86400)
        make(h / "Library/Caches/PalmierPro/ImageVideos/a")
        make(h / ".npm/_cacache/a")
        make(h / ".npm/_npx/abc/a", age=5 * 86400)
        age_tree(h / ".npm/_npx/abc", 5 * 86400)
        make(h / "Library/pnpm/store/a")
        make(h / ".cache/uv/a")
        make(h / ".cargo/registry/cache/a")
        make(h / "Library/Developer/Xcode/DerivedData/App-1/a")
        age_tree(h / "Library/Developer/Xcode/DerivedData/App-1", 5 * 86400)
        make(h / "Library/Caches/Google/a")
        make(h / "Library/Caches/Dia/a")
        make(h / ".codex/cache/a")
        rel = lambda paths: sorted(str(Path(p).relative_to(BOX)) for p in paths)
        expect = {
            "engine": [("Remotion bundle caches in video-engine", [f"{h.name}/Documents/rik-code/projects/video-engine/shorts/video-editor/.bundle-cache"], None, "remotion-bundle-cache"),
                       ("Remotion temp bundles older than 1 day", [f"{tmp.name}/remotion-webpack-bundle-1"], None, "remotion-temp"),
                       ("HyperFrames frame cache", [f"{tmp.name}/hyperframes-extract-cache-{os.getuid()}"], None, "hf-frame-cache"),
                       ("Next.js .next build folders untouched 2+ days", [f"{h.name}/Documents/rik-code/projects/web/.next"], None, "next-build"),
                       ("Palmier ImageVideos + MediaVisualCache", [f"{h.name}/Library/Caches/PalmierPro/ImageVideos"], None, "palmier-cache")],
            "packages": [("npm download cache (_cacache)", [], None, "npm-cache"),
                         ("npx installs untouched 2+ days and not running", [f"{h.name}/.npm/_npx/abc"], None, "npx"),
                         ("pnpm store, unreferenced packages only", [], None, "pnpm-store"),
                         ("uv cache", [], None, "uv-cache"), ("pip cache", [], None, "pip-cache"),
                         ("bun cache", [], None, "bun-cache"),
                         ("cargo registry cache + node-gyp headers", [f"{h.name}/.cargo/registry/cache"], None, "cargo-registry")],
            "xcode": [("Xcode DerivedData untouched 2+ days", [f"{h.name}/Library/Developer/Xcode/DerivedData/App-1"], None, "xcode-derived")],
            "apps": [("Chrome web cache (~/Library/Caches/Google)", [f"{h.name}/Library/Caches/Google"], None, "chrome-cache"),
                     ("Dia web cache", [f"{h.name}/Library/Caches/Dia"], None, "dia-cache"),
                     ("Codex temp + cache", [f"{h.name}/.codex/cache"], None, "codex-tmp")],
        }
        for tier, want in expect.items():
            with self.subTest(tier=tier):
                rows = [r for r in self.tiers.plan(tier) if r["id"] != "xcode-tmp-derived" and r["id"] != "rust-target"]
                got = [(r["label"], rel(r["paths"]), r["skip"], r["id"]) for r in rows]
                self.assertEqual(got, [(a, sorted(b), c, d) for a, b, c, d in want])
                for r in rows:
                    self.assertTrue(r["bytes"] > 0 or r["id"] in ("npm-cache", "pnpm-store", "uv-cache", "pip-cache", "bun-cache")
                                    or r["measured"] == [], r["label"])

    def test_a_category_with_an_open_file_is_skipped_and_the_rest_goes(self):
        a, b = make(self.home / "Library/Caches/go-build/x"), make(self.home / "go/pkg/mod/cache/y")
        self.held = [("go", "5", real(a))]
        row = self.clean("go-cache")["go-cache"]
        self.assertTrue(a.exists() and not b.exists(), row)
        self.assertEqual([(Path(s["path"]).name, s["why"]) for s in row["skipped"]], [("go-build", "go has it open")])
        make(b)
        self.held = [("zsh", "cwd", real(b.parent))]                        # a shell standing inside also counts
        self.assertEqual(self.clean("go-cache")["go-cache"]["skipped"][-1]["why"], "zsh has it open")
        self.assertTrue(b.exists())

    def test_nothing_is_deleted_when_lsof_tells_nothing(self):
        a = make(self.home / "Library/Caches/go-build/x")
        self.held = None
        row = self.clean("go-cache")["go-cache"]
        self.assertTrue(a.exists())
        self.assertEqual(row["error"], "could not check open files")
        cat = {c["id"]: c for c in self.catalog.scan(["go-cache"])}["go-cache"]
        self.assertEqual((cat["size_bytes"], cat["blocked"]), (0, "could not check open files"))

    def test_the_owning_app_is_checked_per_entry_not_per_category(self):
        chrome, dia = make(self.home / "Library/Caches/Google/a"), make(self.home / "Library/Caches/Dia/a")
        fox = make(self.home / "Library/Caches/Firefox/a")
        self.apps = {"Google Chrome", "firefox"}
        row = self.clean("browser-caches")["browser-caches"]
        self.assertTrue(chrome.exists() and fox.exists() and not dia.exists(), row)
        self.assertIsNone(row["error"])
        self.assertEqual(sorted(Path(s["path"]).name for s in row["skipped"]), ["Firefox", "Google"])
        make(dia)
        self.apps = {"Google Chrome", "firefox", "Dia"}
        row = self.clean("browser-caches")["browser-caches"]
        self.assertTrue(dia.exists())
        self.assertIn("is open", row["error"])
        cat = self.catalog.scan(["browser-caches"])[0]
        self.assertTrue(cat["blocked"] and cat["size_bytes"] == 0)

    def test_trash_method_moves_to_the_trash_and_empty_trash_runs_first(self):
        mods = make(self.home / "Documents/site/node_modules/pkg/index.js")
        make(self.home / ".Trash/old-thing.txt")
        self.assertEqual(self.catalog.BY_ID["node-modules"]["method"], "trash")
        res = self.catalog.manual_clean(["node-modules", "trash"])
        self.assertEqual([r["id"] for r in res["per_category"]], ["trash", "node-modules"])
        self.assertFalse(mods.exists())
        self.assertFalse((self.home / ".Trash/old-thing.txt").exists(), "the Trash was emptied")
        self.assertTrue((self.home / ".Trash/node_modules/pkg/index.js").exists(), "this run's move stayed recoverable")
        self.assertTrue((self.home / ".Trash").is_dir())
        row = {r["id"]: r for r in res["per_category"]}["node-modules"]
        self.assertGreater(row["trashed_bytes"], 0)
        make(self.home / "Documents/other/node_modules/a")                    # a second one must not collide
        self.clean("node-modules")
        self.assertTrue((self.home / ".Trash/node_modules 2").exists())

    def test_node_modules_in_use_by_node_stays_and_symlinks_are_never_followed(self):
        busy = make(self.home / "Documents/rik-code/projects/busy/node_modules/a")
        free = make(self.home / "Documents/rik-code/projects/free/node_modules/a")
        outside = make(BOX / f"elsewhere{next(COUNTER)}/node_modules/keep.txt")
        (self.home / "Documents/link").mkdir()
        (self.home / "Documents/link/node_modules").symlink_to(outside.parent)
        self.held = [("node", "cwd", real(busy.parent.parent))]
        row = self.clean("node-modules")["node-modules"]
        self.assertTrue(busy.exists() and not free.exists() and outside.exists(), row)
        self.assertIn("node is running from busy", [s["why"] for s in row["skipped"]])

    def test_user_logs_deletes_old_files_never_the_folder_or_the_two_protected_logs(self):
        logs = self.home / "Library/Logs"
        old1, new1 = make(logs / "Adobe/old.log", age=9 * 86400), make(logs / "Adobe/new.log", age=3600)
        keep = [make(logs / "render-queue.jsonl", age=30 * 86400), make(logs / "disk-guard.log", age=30 * 86400)]
        diag = make(logs / "DiagnosticReports/crash.ips", age=30 * 86400)
        row = self.clean("user-logs")["user-logs"]
        self.assertFalse(old1.exists())
        self.assertTrue(new1.exists() and all(k.exists() for k in keep) and diag.exists() and logs.is_dir())
        self.assertGreater(row["recovered_bytes"], 0)

    def test_agent_cli_versions_keeps_the_newest(self):
        d = self.home / ".local/share/claude/versions"
        v = [make(d / "1.0.0", age=30 * 86400), make(d / "1.1.0", age=20 * 86400), make(d / "1.2.0", age=1 * 86400)]
        self.clean("agent-cli-versions")
        self.assertEqual([p.exists() for p in v], [False, False, True])

    def test_dry_run_deletes_nothing_and_reports_the_size(self):
        a = make(self.home / "Library/Caches/go-build/x", size=8192)
        res = self.catalog.manual_clean(["go-cache", "no-such-category"], dry_run=True)
        self.assertTrue(a.exists())
        rows = {r["id"]: r for r in res["per_category"]}
        self.assertGreaterEqual(rows["go-cache"]["recovered_bytes"], 8192)
        self.assertEqual(rows["no-such-category"]["error"], "unknown category")
        self.assertEqual(res["recovered_bytes"], rows["go-cache"]["recovered_bytes"])

    def test_catalog_json_has_the_contract_fields(self):
        make(self.home / "Library/Caches/go-build/x")
        cat = self.catalog.public(self.catalog.scan(["go-cache"], approved=[])[0])
        self.assertEqual(sorted(cat), sorted(["id", "label", "group", "risk", "one_click", "method", "why", "regenerates",
                                              "size_bytes", "paths", "blocked", "skipped", "unattended_tier", "approved"]))
        json.dumps(cat)
        self.assertEqual((cat["unattended_tier"], cat["approved"]), (None, False))
        pk = self.catalog.public(self.catalog.scan(["npm-cache"], approved=["packages"])[0])
        self.assertEqual((pk["unattended_tier"], pk["approved"]), ("packages", True))


class ConfigCommands(unittest.TestCase):
    def setUp(self):
        self.cfg = BOX / f"cfg{next(COUNTER)}.json"
        self.cfg.write_text(json.dumps({**CFG, "swap_limit_gb": 8, "an_unknown_key": [1, 2]}))
        self.env = {"DISK_GUARD_CONFIG": str(self.cfg), "DISK_GUARD_LOG": str(BOX / "cfg.log")}

    def dg(self, *args, stdin=None):
        env = {**os.environ, **self.env}
        r = subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), *args], capture_output=True, text=True,
                           env=env, input=stdin, timeout=120)
        return r, json.loads(r.stdout) if r.stdout.strip().startswith("{") else None

    def test_config_document_shape(self):
        r, doc = self.dg("config", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(doc), ["config", "editable", "stop_kinds", "tiers"])
        self.assertEqual(doc["config"]["swap_limit_gb"], 8)
        self.assertEqual([t["id"] for t in doc["tiers"]], ["engine", "packages", "xcode", "apps", "icloud", "old-renders",
                                                           "media-work", "delivered-shorts"])
        self.assertEqual(sorted(doc["tiers"][0]), ["cost", "id", "title"])
        self.assertEqual([k["id"] for k in doc["stop_kinds"]], ["orphan-headless", "ended-session-servers", "idle-servers"])
        self.assertEqual(sorted(doc["editable"]), sorted(["swap_limit_gb", "pressure_limit", "threshold_gb", "critical_gb",
                                                          "heavy_min_free_gb", "session_warn_over", "approved_tiers",
                                                          "approved_stop_kinds", "swap_warn_gb", "swap_hard_gb",
                                                          "heavy_warn_free_gb", "override_floor_gb", "wait_notify_min",
                                                          "swap_needs_pressure", "swap_hold_s", "battery_warn_pct"]))
        self.assertEqual(doc["editable"]["swap_limit_gb"], {"type": "number", "min": 1, "max": 64, "choices": None})
        self.assertEqual(doc["editable"]["pressure_limit"]["choices"], [2, 4])

    def test_bad_keys_and_values_exit_2_and_change_nothing(self):
        before = self.cfg.read_text()
        for key, value in (("swap_limit_gb", "0"), ("swap_limit_gb", "65"), ("swap_limit_gb", '"8"'), ("swap_limit_gb", "true"),
                           ("swap_limit_gb", "nope"), ("pressure_limit", "3"), ("session_warn_over", "2.5"),
                           ("threshold_gb", "4"), ("critical_gb", "101"), ("heavy_min_free_gb", "-1"),
                           ("approved_tiers", '["engine", "no-such-tier"]'), ("approved_tiers", '"engine"'),
                           ("approved_stop_kinds", '["everything"]'), ("sandisk", '"/x"'), ("protected_ports", "{}")):
            with self.subTest(key=key, value=value):
                r, doc = self.dg("config-set", key, value)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn("error", doc)
        self.assertEqual(self.cfg.read_text(), before)

    def test_a_good_value_is_written_keeping_every_other_key_and_comes_back_in_config(self):
        r, doc = self.dg("config-set", "swap_limit_gb", "6")
        self.assertEqual((r.returncode, doc["config"]["swap_limit_gb"]), (0, 6), r.stdout + r.stderr)
        r, doc = self.dg("config-set", "approved_tiers", '["engine", "packages", "engine"]')
        self.assertEqual(doc["config"]["approved_tiers"], ["engine", "packages"])
        self.assertEqual(self.dg("config-set", "pressure_limit", "2")[1]["config"]["pressure_limit"], 2)
        self.assertEqual(self.dg("config-set", "session_warn_over", "9")[1]["config"]["session_warn_over"], 9)
        on_disk = json.loads(self.cfg.read_text())
        self.assertEqual((on_disk["swap_limit_gb"], on_disk["an_unknown_key"], on_disk["protected_ports"]),
                         (6, [1, 2], CFG["protected_ports"]))
        self.assertEqual(self.dg("config", "--json")[1]["config"]["swap_limit_gb"], 6)
        self.assertIn("config-set swap_limit_gb: 8 -> 6", (BOX / "cfg.log").read_text())

    def test_a_corrupt_config_is_left_alone(self):
        self.cfg.write_text("{not json")
        r, doc = self.dg("config-set", "swap_limit_gb", "6")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.cfg.read_text(), "{not json")

    def test_a_changed_swap_limit_flips_can_start(self):
        extra = {"DISK_GUARD_CONFIG": str(self.cfg)}
        self.assertEqual(run("can-start", "heavy", extra=extra).returncode, 0)             # fake swap 5 GB, limit 8
        self.assertEqual(self.dg("config-set", "swap_limit_gb", "3")[0].returncode, 0)
        r = run("can-start", "heavy", extra=extra)
        self.assertEqual(r.returncode, 75, r.stdout)
        self.assertIn("swap 5.0 GB (limit 3)", r.stdout)
        self.dg("config-set", "swap_limit_gb", "12")
        self.assertEqual(run("can-start", "heavy", extra=extra).returncode, 0)

    def test_veto_from_the_command_line(self):
        keep = make(BOX / "veto-cli/FINAL.mp4")
        free = make(BOX / "veto-cli/take.mov")
        r, doc = self.dg("veto", "--json", stdin=f"{keep}\n{free}\n\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([v["path"] for v in doc["vetoed"]], [str(keep)])
        self.assertEqual(sorted(doc["vetoed"][0]), ["path", "why"])


class StopPid(unittest.TestCase):
    """stop-pid against a dummy web server this test starts. Nothing else is ever signalled."""

    def setUp(self):
        self.dummy = subprocess.Popen([sys.executable, "-m", "http.server", "0", "--bind", "127.0.0.1"], cwd=BOX,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            self.ports = machine.ports()[0].get(self.dummy.pid)
            if self.ports:
                break
            time.sleep(0.1)

    def tearDown(self):
        if self.dummy.poll() is None:
            self.dummy.kill()
        self.dummy.wait()

    def rows(self, cfg):
        procs = machine.processes()
        machine.classify(procs)
        rows, _ = machine.candidates(procs, machine.sessions(procs, 30), cfg, {})
        return [r for r in rows if self.dummy.pid in r["pids"]]

    def test_refuses_an_unknown_pid_and_a_pid_that_is_not_a_tree_root(self):
        rows = self.rows(CFG)
        for pid in (2 ** 22 + 12345, os.getpid(), 1):
            self.assertEqual(guard.stop_pid(pid, CFG, rows, log=lambda _m: None)["stopped"], 0)
            self.assertIn("not a dev server", guard.stop_pid(pid, CFG, rows, log=lambda _m: None)["refused"])
        self.assertIsNone(self.dummy.poll())

    def test_refuses_a_protected_port_even_from_a_stale_row(self):
        cfg = {**CFG, "protected_ports": {str(min(self.ports)): "test studio"}}
        res = guard.stop_pid(self.dummy.pid, cfg, self.rows(cfg), log=lambda _m: None)
        self.assertEqual(res["stopped"], 0)
        self.assertIn("protected", res["refused"])
        stale = [{**r, "protected": None} for r in self.rows(cfg)]           # the snapshot was taken before the port was added
        res = guard.stop_pid(self.dummy.pid, cfg, stale, log=lambda _m: None)
        self.assertEqual((res["stopped"], res["refused"]), (0, "it is on a protected port"))
        self.assertIsNone(self.dummy.poll())

    def test_refuses_a_tree_something_is_connected_to(self):
        import socket
        rows = self.rows(CFG)
        with socket.create_connection(("127.0.0.1", min(self.ports)), timeout=5):
            conns = machine.ports()[1]
            self.assertTrue(machine.used_from_outside(set(rows[0]["pids"]), sorted(self.ports), conns))
            res = guard.stop_pid(self.dummy.pid, CFG, [{**rows[0], "connected": False}], log=lambda _m: None)
        self.assertEqual((res["stopped"], res["refused"]), (0, "something is connected to it now"))
        self.assertIsNone(self.dummy.poll())

    def test_stops_the_dummy_without_an_approved_kind(self):
        self.assertEqual(CFG["approved_stop_kinds"], [])
        res = guard.stop_pid(self.dummy.pid, CFG, self.rows(CFG), log=lambda _m: None)
        self.assertEqual((res["stopped"], res["refused"]), (1, None))
        self.assertIsNotNone(self.dummy.wait(timeout=10))

    def test_the_command_answers_in_json_for_an_unknown_pid(self):
        r = run("stop-pid", str(2 ** 22 + 777), "--json", extra={"DISK_GUARD_LOG": str(BOX / "stop.log")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads(r.stdout)
        self.assertEqual((doc["stopped"], sorted(doc)), (0, ["refused", "stopped"]))
        self.assertIn("not a dev server", doc["refused"])


class StateAdditions(unittest.TestCase):
    def test_status_json_carries_stop_first_and_a_verdict_and_can_stop_on_every_background_row(self):
        import argparse
        import contextlib
        import io
        from unittest import mock

        import disk_guard
        state = BOX / "g3-state"
        with mock.patch.object(disk_guard, "STATE", state), mock.patch.dict(os.environ, QUIET), \
                contextlib.redirect_stdout(io.StringIO()):
            disk_guard.cmd_line(argparse.Namespace(cached=False))
        doc = json.loads((state / "status.json").read_text())
        self.assertIsInstance(doc["stop_first"], str)
        self.assertTrue(doc["stop_first"])
        for row in doc["mem"]["background"]:
            self.assertIsInstance(row["verdict"], str)
            self.assertEqual(row["can_stop"], not row["protected"] and not row["connected"])
        self.assertEqual(len((state / "status").read_text().strip().splitlines()), 1)
        self.assertIs(guard.verdict, machine.verdict)

    def test_verdict_text_is_the_one_orphans_prints(self):
        row = {"pid": 7, "protected": "Rik's Studio", "connected": False, "kind": None, "quiet_h": 1.0}
        self.assertEqual(machine.verdict(row, set()), "PROTECTED, never stopped (Rik's Studio)")
        row.update(protected=None, connected=True)
        self.assertEqual(machine.verdict(row, set()), "in use: something is connected to it")
        row.update(connected=False)
        self.assertIn("left alone", machine.verdict(row, set()))


class QueuePrune(unittest.TestCase):
    """render_queue.sh's prune_work and sweep_tmp, now `disk_guard.py queue-prune`, in a prune root and a TMPDIR of their own."""

    def setUp(self):
        n = next(COUNTER)
        self.root, self.tmp = BOX / f"qp-root{n}", BOX / f"qp-tmp{n}"
        self.root.mkdir()
        self.tmp.mkdir()

    def prune(self, *args, **env):
        e = {**os.environ, "RENDER_QUEUE_PRUNE_ROOT": str(self.root), "TMPDIR": str(self.tmp) + "/",
             "DISK_GUARD_LOG": str(BOX / "qp.log"), **env}
        return subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), "queue-prune", *args],
                              capture_output=True, text=True, env=e, timeout=180)

    def folder(self, path, age=3 * 86400, files=2):
        for i in range(files):
            make(Path(path) / f"f{i}.bin", size=100_000)
        age_tree(path, age)
        return Path(path)

    def test_removes_old_work_folders_keeps_fresh_open_symlinked_and_prints_the_queues_lines(self):
        stale, stale2 = self.folder(self.root / "s1/work"), self.folder(self.root / "s2/_work")
        fresh = self.folder(self.root / "s3/work", age=3600)
        mixed = self.folder(self.root / "s4/work")
        make(mixed / "new.bin")                                                    # one file changed an hour ago: in flight
        busy = self.folder(self.root / "s5/work")
        target = self.folder(BOX / f"qp-linked{next(COUNTER)}")
        (self.root / "s6").mkdir()
        (self.root / "s6/work").symlink_to(target)
        self.folder(self.root / "s7/work", files=0)                                # empty: nothing changed, pruned
        self.folder(self.root / "s8/other-name")
        with (busy / "f0.bin").open("rb"):                                          # an open file inside
            r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p.exists() for p in (stale, stale2, fresh, mixed, busy, target, self.root / "s7/work")],
                         [False, False, True, True, True, True, False], r.stderr)
        self.assertTrue((self.root / "s8/other-name").exists())
        lines = r.stderr.strip().splitlines()
        self.assertIn(f"render_queue: pruned stale cache {stale} (" , "\n".join(lines))
        import re
        self.assertTrue(any(re.fullmatch(rf"render_queue: pruned stale cache {re.escape(str(stale))} \([0-9.]+[BKMG]\)", l)
                            for l in lines), lines)
        self.assertTrue(any(l.startswith(f"render_queue: left {busy} alone, ") and "has it open" in l for l in lines), lines)

    def test_sweeps_old_plates_spec_folders_from_tmpdir_and_says_how_many(self):
        old1, old2 = self.folder(self.tmp / "plates-spec-1"), self.folder(self.tmp / "plates-spec-2")
        young = self.folder(self.tmp / "plates-spec-3", age=600)
        other = self.folder(self.tmp / "some-other-folder")
        r = self.prune("--tmp-only")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p.exists() for p in (old1, old2, young, other)], [False, False, True, True])
        self.assertEqual(r.stderr.strip(), "render_queue: swept 2 stale engine temp folders from $TMPDIR")
        self.assertEqual(self.prune("--tmp-only").stderr, "")

    def test_tmp_only_leaves_work_folders_alone_and_the_full_run_does_both(self):
        work = self.folder(self.root / "s1/work")
        plates = self.folder(self.tmp / "plates-spec-9")
        self.prune("--tmp-only")
        self.assertTrue(work.exists() and not plates.exists())
        make(plates / "a")
        age_tree(plates)
        r = self.prune()
        self.assertFalse(work.exists() or plates.exists(), r.stderr)

    def test_the_hours_come_from_the_environment(self):
        work = self.folder(self.root / "s1/work", age=2 * 3600)
        self.prune()
        self.assertTrue(work.exists())
        self.prune(RENDER_QUEUE_PRUNE_HOURS="1")
        self.assertFalse(work.exists())

    def test_nothing_outside_the_root_is_touched_and_a_missing_root_is_fine(self):
        outside = self.folder(BOX / f"qp-outside{next(COUNTER)}/work")
        r = self.prune(RENDER_QUEUE_PRUNE_ROOT=str(self.root / "does-not-exist"))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertTrue(outside.exists())
        (self.root / "s1").symlink_to(outside.parent)                                # an item that is a link out of the root
        r = self.prune()
        self.assertTrue(outside.exists(), r.stderr)

    def test_a_protected_folder_inside_the_root_is_never_removed(self):
        work = self.folder(self.root / "s1/work")
        make(work / ".hyperframes/video-state.json")
        age_tree(work)
        r = self.prune()
        self.assertTrue(work.exists(), r.stderr)
        self.assertIn(".hyperframes", r.stderr)


# ---------------------------------------------------------------- 27 Nov 2026: calibrated limits, waits that report and
# wake, the live tick, the one override
import disk_guard  # noqa: E402
import waits  # noqa: E402


def mem_at(swap, pressure=1):
    return {"swap_used_gb": swap, "pressure": pressure, "pressure_name": machine.PRESSURE[pressure]}


class Calibrated(unittest.TestCase):
    CFG = {**CFG, "swap_limit_gb": 10, "swap_hard_gb": 14, "swap_needs_pressure": True, "swap_warn_gb": 8,
           "pressure_limit": 4, "heavy_min_free_gb": 8, "heavy_warn_free_gb": 12}

    def test_swap_over_the_limit_refuses_only_with_pressure_until_the_hard_limit(self):
        c = self.CFG
        self.assertEqual(machine.blockers(mem_at(11, 1), 40, c), [])
        self.assertIn("with pressure warning", machine.blockers(mem_at(11, 2), 40, c)[0])
        self.assertEqual(machine.blockers(mem_at(14.1, 1), 40, c), ["swap 14.1 GB (hard limit 14)"])
        self.assertEqual(machine.blockers(mem_at(3, 4), 40, c), ["memory pressure critical"])
        self.assertTrue(machine.memory_over(mem_at(11, 2), c) and not machine.memory_over(mem_at(11, 1), c))

    def test_the_old_rule_is_kept_when_swap_needs_pressure_is_off(self):
        c = {**self.CFG, "swap_needs_pressure": False}
        self.assertEqual(machine.blockers(mem_at(10, 1), 40, c), ["swap 10 GB (limit 10)"])

    def test_the_warn_band_says_what_is_close_and_refuses_nothing(self):
        c = self.CFG
        w = machine.warnings(mem_at(9, 2), 10, c)
        self.assertEqual(len(w), 3, w)
        self.assertTrue(w[0].startswith("swap 9 GB (warn at 8") and w[1] == "pressure warning" and "warn under 12" in w[2])
        self.assertEqual(machine.blockers(mem_at(9, 2), 10, c), [])
        self.assertEqual(machine.warnings(mem_at(5, 1), 30, c), [])

    def test_frees_it_names_the_smallest_single_step_that_is_enough(self):
        snap = {**mem_at(11.2, 2), "background": [], "sessions": [],
                "apps": [{"app": "Google Chrome", "mem_gb": 8.8}, {"app": "Notion", "mem_gb": 2.1}, {"app": "x", "mem_gb": 0.2}]}
        self.assertEqual(machine.free_it(snap, 40, self.CFG), "quit Notion: 2.1 GB")
        snap["swap_used_gb"] = 13.9
        self.assertEqual(machine.free_it(snap, 40, self.CFG), "close tabs in or quit Chrome: 8.8 GB")
        self.assertEqual(machine.free_it({**snap, **mem_at(5, 1)}, 40, self.CFG), "")
        self.assertIn("GB of disk", machine.free_it({**snap, **mem_at(5, 1)}, 5, self.CFG))


class GuardBox(unittest.TestCase):
    """A fresh state folder, config and queue per test, with the module paths pointed at them."""
    def setUp(self):
        self.box = Path(tempfile.mkdtemp(prefix="g27-", dir=BOX))
        for d in ("state", "queue"):
            (self.box / d).mkdir()
        self.cfg = self.box / "config.json"
        self.cfg.write_text(json.dumps(CFG))
        self.env = {"DISK_GUARD_STATE": str(self.box / "state"), "DISK_GUARD_CONFIG": str(self.cfg),
                    "RENDER_QUEUE_DIR": str(self.box / "queue"), "RENDER_QUEUE_HISTORY": str(self.box / "rq.jsonl"),
                    "DISK_GUARD_LOG": str(self.box / "log")}
        self.saved = (disk_guard.STATE, disk_guard.CONFIG, disk_guard.QUEUE, disk_guard.LOG)
        disk_guard.STATE, disk_guard.CONFIG = self.box / "state", self.cfg
        disk_guard.QUEUE, disk_guard.LOG = self.box / "queue", self.box / "log"
        self.old_env = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)

    def tearDown(self):
        disk_guard.STATE, disk_guard.CONFIG, disk_guard.QUEUE, disk_guard.LOG = self.saved
        for k, v in self.old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def g(self, *args, extra=None, **kw):
        return run(*args, extra={**self.env, **(extra or {})}, **kw)

    def ticket(self, pid, label="rikgpt|9|reel render", state="waiting", queued=None):
        p = self.box / "queue" / f"{int(queued or time.time()):010d}-{pid:07d}"
        p.write_text(f"label={label}\npid={pid}\nqueued={int(queued or time.time())}\nstate={state}\nclass=heavy\n")
        return p


class SwapHold(GuardBox):
    def test_a_short_swap_spike_does_not_refuse_but_a_held_one_does(self):
        cfg = {**CFG, "swap_limit_gb": 14, "swap_hold_s": 60, "swap_hard_gb": 18, "swap_needs_pressure": False}
        self.cfg.write_text(json.dumps(cfg))
        now = time.time()
        st = self.box / "state/swap_recent.json"
        st.write_text(json.dumps([[now - 90, 9.0], [now - 40, 10.0], [now - 5, 15.0]]))
        self.assertEqual(self.g("can-start", "heavy", extra={"DISK_GUARD_FAKE_SWAP_GB": "15"}).returncode, 0)
        st.write_text(json.dumps([[now - 90, 14.5], [now - 40, 15.0], [now - 5, 15.0]]))
        r = self.g("can-start", "heavy", extra={"DISK_GUARD_FAKE_SWAP_GB": "15"})
        self.assertEqual(r.returncode, guard.REFUSED)
        self.assertIn("held 1 min", r.stdout)
        st.write_text(json.dumps([[now - 90, 9.0], [now - 5, 9.0]]))
        self.assertEqual(self.g("can-start", "heavy", extra={"DISK_GUARD_FAKE_SWAP_GB": "18.5"}).returncode, guard.REFUSED)

    def test_without_recent_readings_the_current_value_counts(self):
        self.cfg.write_text(json.dumps({**CFG, "swap_limit_gb": 14, "swap_hold_s": 60}))
        self.assertEqual(self.g("can-start", "heavy", extra={"DISK_GUARD_FAKE_SWAP_GB": "15"}).returncode, guard.REFUSED)


class Override(GuardBox):
    def test_needs_a_why_and_lets_heavy_jobs_through_then_turns_off(self):
        self.assertEqual(self.g("override", "30").returncode, 2)
        self.assertEqual(self.g("can-start", "heavy", extra=FULL).returncode, guard.REFUSED)
        r = self.g("override", "30m", "--why", "Rik: go anyway")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.g("can-start", "heavy", extra=FULL)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("let through by the override", r.stdout)
        self.assertIn("override ON", (self.box / "log").read_text())
        self.assertEqual(json.loads(self.g("override", "--json").stdout)["override"]["why"], "Rik: go anyway")
        self.g("override", "off")
        self.assertEqual(self.g("can-start", "heavy", extra=FULL).returncode, guard.REFUSED)
        events = [json.loads(l)["event"] for l in (self.box / "state/overrides.jsonl").read_text().splitlines()]
        self.assertEqual(events, ["on", "off"])

    def test_the_disk_floor_holds_and_an_expired_override_is_off(self):
        self.g("override", "10", "--why", "t")
        r = self.g("can-start", "heavy", extra={**FULL, "DISK_GUARD_FAKE_FREE_GB": "2"})
        self.assertEqual(r.returncode, guard.REFUSED)
        self.assertIn("holds even with the override", r.stdout)
        doc = json.loads((self.box / "state/override.json").read_text())
        (self.box / "state/override.json").write_text(json.dumps({**doc, "until": time.time() - 1}))
        self.assertEqual(self.g("can-start", "heavy", extra=FULL).returncode, guard.REFUSED)

    def test_minutes_are_capped(self):
        self.assertEqual(self.g("override", "999", "--why", "t").returncode, 2)


class Waits(GuardBox):
    def queue_call(self, *swaps):
        """Asks like render_queue.sh: from a subshell of the bash that owns the ticket, once per swap value."""
        ask = f'mg=$(DISK_GUARD_FAKE_SWAP_GB=%s {sys.executable} -B {GUARD / "guard.py"} can-start heavy --quick); echo "$mg"; '
        script = (f'printf "label=gmp|EP41|r1b\\npid=$$\\nqueued=$(date +%s)\\nstate=waiting\\nclass=heavy\\n" > '
                  f'"{self.box}/queue/0000000001-$$"; ' + "".join(ask % v for v in swaps))
        env = {**os.environ, **QUIET, **self.env}
        env.pop("RENDER_QUEUE_HELD", None)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=30)

    def events(self):
        p = self.box / "state/waits.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    def test_a_refused_queue_job_is_recorded_with_its_wake_command_and_ends_when_admitted(self):
        r = self.queue_call("14.2", "14.2", "5")
        self.assertIn("guard.py wait-for job 'gmp|EP41|r1b'", r.stdout)
        self.assertEqual([e["event"] for e in self.events()], ["waiting", "admitted"], r.stdout)
        self.assertEqual(list((self.box / "state/waits").glob("*.json")), [])

    def test_a_plain_can_start_records_nothing(self):
        self.g("can-start", "heavy", "--quick", extra=FULL)
        self.assertEqual(self.events(), [])

    def test_the_sweep_ends_waits_of_jobs_that_started_or_left(self):
        dummy = subprocess.Popen(["sleep", "30"])
        try:
            t = waits.read_ticket(self.ticket(dummy.pid))
            waits.note_wait(t, ["swap 14 GB (limit 8)"], "quit Dia: 8 GB")
            rows = waits.sweep()
            self.assertEqual([r["label"] for r in rows], ["rikgpt|9|reel render"])
            self.ticket(dummy.pid, state="running", queued=int(t["queued"]))
            self.assertEqual(waits.sweep(), [])
            self.assertEqual(self.events()[-1]["event"], "started")
        finally:
            dummy.kill()
        waits.note_wait({**t, "ticket": "0000000002-0000001"}, ["x"], "")
        self.assertEqual(waits.sweep(), [])
        self.assertEqual(self.events()[-1]["event"], "left the queue")

    def test_the_tick_shows_held_jobs_in_the_line_and_keeps_the_process_picture(self):
        dummy = subprocess.Popen(["sleep", "30"])
        try:
            waits.note_wait(waits.read_ticket(self.ticket(dummy.pid)), ["swap 14.2 GB (limit 8)"], "")
            r = subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), "tick"], capture_output=True,
                               text=True, env={**os.environ, **FULL, **self.env}, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            line = (self.box / "state/status").read_text()
            self.assertIn("1 held by the guard", line)
            self.assertIn("as of ", line)
            doc = json.loads((self.box / "state/status.json").read_text())
            self.assertEqual(doc["waits"][0]["label"], "rikgpt|9|reel render")
        finally:
            dummy.kill()


class WaitFor(GuardBox):
    def wf(self, *args, extra=None, timeout=30):
        env = {**os.environ, **QUIET, **self.env, "GUARD_WAIT_EVERY_S": "0.2", **(extra or {})}
        return subprocess.run([sys.executable, "-B", str(GUARD / "guard.py"), "wait-for", *args], capture_output=True,
                              text=True, env=env, timeout=timeout)

    def test_file_appears_and_holds_still(self):
        f = self.box / "out.mp4"
        writer = subprocess.Popen(["bash", "-c", f"sleep 0.5; echo a > {f}"])
        r = self.wf("file", str(f), "--stable", "1s")
        writer.wait()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("has not changed for 1 s", r.stdout)

    def test_times_out_with_exit_4(self):
        r = self.wf("file", str(self.box / "never"), "--timeout", "1s")
        self.assertEqual(r.returncode, waits.TIMED_OUT)
        self.assertIn("timed out", r.stdout)

    def test_pid_ends(self):
        import threading
        dummy = subprocess.Popen(["sleep", "0.6"])
        threading.Thread(target=dummy.wait, daemon=True).start()      # reaped, so it does not linger as a zombie
        self.assertEqual(self.wf("pid", str(dummy.pid)).returncode, 0)

    def test_job_starts_or_finishes_or_gives_up(self):
        owner = subprocess.Popen(["sleep", "30"])
        try:
            q = int(time.time())
            self.ticket(owner.pid, label="gmp|EP41|r1b", queued=q)
            flip = subprocess.Popen(["bash", "-c", f"sleep 0.6; printf 'label=gmp|EP41|r1b\\npid={owner.pid}\\nqueued={q}"
                                     f"\\nstate=running\\nclass=heavy\\n' > {self.box}/queue/{q:010d}-{owner.pid:07d}"])
            r = self.wf("job", "EP41|r1b")
            flip.wait()
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("started after", r.stdout)
            done = subprocess.Popen(["bash", "-c", f"sleep 0.6; echo '{json.dumps({'label': 'gmp|EP41|r1b', 'queued': q, 'started': q + 60, 'ended': q + 400, 'rc': 0})}' >> {self.box}/rq.jsonl; rm {self.box}/queue/*"])
            r = self.wf("job", "gmp|EP41|r1b", "--until", "done")
            done.wait()
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("finished, exit 0", r.stdout)
            self.ticket(owner.pid, label="gmp|EP41|r2", queued=q + 5)
            gone = subprocess.Popen(["bash", "-c", f"sleep 0.6; rm {self.box}/queue/*"])
            r = self.wf("job", "gmp|EP41|r2", "--until", "done")
            gone.wait()
            self.assertEqual(r.returncode, waits.GAVE_UP, r.stdout)
            self.assertIn("without starting", r.stdout)
        finally:
            owner.kill()

    def test_mount_uses_the_live_check(self):
        folder = self.box / "Drive"
        r = self.wf("mount", "sandisk", "--timeout", "1s", extra={"DISK_GUARD_FAKE_SANDISK": str(folder)})
        self.assertEqual(r.returncode, waits.TIMED_OUT)
        folder.mkdir()
        self.assertEqual(self.wf("mount", "sandisk", extra={"DISK_GUARD_FAKE_SANDISK": str(folder)}).returncode, 0)

    def test_heavy_waits_for_admission(self):
        self.assertEqual(self.wf("heavy", "--timeout", "1s", extra=FULL).returncode, waits.TIMED_OUT)
        self.assertEqual(self.wf("heavy").returncode, 0)

    def test_a_signal_ends_it_with_143_and_says_to_start_it_again(self):
        env = {**os.environ, **QUIET, **self.env, "GUARD_WAIT_EVERY_S": "0.2"}
        p = subprocess.Popen([sys.executable, "-B", str(GUARD / "guard.py"), "wait-for", "file", str(self.box / "no")],
                             stdout=subprocess.PIPE, text=True, env=env)
        time.sleep(1)
        regs = list((self.box / "state/waiters").glob("*.json"))
        self.assertEqual(len(regs), 1)
        p.terminate()
        out, _ = p.communicate(timeout=10)
        self.assertEqual(p.returncode, waits.STOPPED)
        self.assertIn("start the same wait-for once more", out)
        self.assertEqual(list((self.box / "state/waiters").glob("*.json")), [])


class Policy(unittest.TestCase):
    """The two rik-media tiers on a throwaway media folder and Desk."""
    def setUp(self):
        import policy
        import tiers
        self.policy, self.tiers = policy, tiers
        self.root = Path(tempfile.mkdtemp(prefix="pol-", dir=BOX))
        self.media, self.desk = self.root / "media", self.root / "desk"
        (self.desk / "rounds").mkdir(parents=True)
        (self.desk / "feedback").mkdir()
        self.saved = (policy.MEDIA, policy.DESK_DATA)
        policy.MEDIA, policy.DESK_DATA = self.media, self.desk
        old = time.time() - 10 * 86400
        for proj, final in (("RikGPT/2026-11-01-done", True), ("RikGPT/2026-11-02-live", True), ("RikGPT/2026-11-03-open", False)):
            d = self.media / proj
            for sub in ("work/cache", "renders", "final", "source"):
                (d / sub).mkdir(parents=True)
            (d / "work/cache/big.bin").write_bytes(b"x" * (60 * 1024 * 1024))
            for v in (1, 2, 3):
                (d / f"renders/cut_v{v}.mp4").write_bytes(b"x" * (21 * 1024 * 1024))
            if final:
                (d / "final/cut.mp4").write_bytes(b"f")
            (d / "source/take.mov").write_bytes(b"t")
            for f in d.rglob("*"):
                os.utime(f, (old, old))
        # a hardlink of v2 into final/ in the done project frees nothing, so it is never listed
        os.link(self.media / "RikGPT/2026-11-01-done/renders/cut_v2.mp4", self.media / "RikGPT/2026-11-01-done/final/v2.mp4")
        (self.desk / "rounds/b1-r1.json").write_text(json.dumps(
            {"id": "b1-r1", "clips": [{"render": "RikGPT/2026-11-02-live/renders/cut_v1.mp4"},
                                      {"video": "RikGPT/2026-11-02-live/work/cache/big.bin"}]}))

    def tearDown(self):
        self.policy.MEDIA, self.policy.DESK_DATA = self.saved

    def test_work_goes_only_for_delivered_projects_not_shown_on_the_desk(self):
        rows = self.policy.t_media_work(self.tiers.entry)
        going = [e["label"] for e in rows if not e["skip"]]
        kept = {e["label"]: e["skip"] for e in rows if e["skip"]}
        self.assertEqual(going, ["RikGPT/2026-11-01-done/work"])
        self.assertIn("live Desk round", kept["RikGPT/2026-11-02-live/work"])
        self.assertNotIn("RikGPT/2026-11-03-open/work", going + list(kept))      # no final: not a candidate

    def test_old_renders_keep_the_newest_hardlinks_and_what_a_round_shows_and_delete_on_run(self):
        rows = self.policy.t_old_renders(self.tiers.entry)
        paths = sorted(str(p.relative_to(self.media)) for e in rows if not e["skip"] for p in e["paths"])
        self.assertEqual(paths, ["RikGPT/2026-11-01-done/renders/cut_v1.mp4", "RikGPT/2026-11-02-live/renders/cut_v2.mp4"])
        self.policy.delete_victims(rows, log=lambda _m: None)
        self.assertFalse((self.media / "RikGPT/2026-11-01-done/renders/cut_v1.mp4").exists())
        for keep in ("2026-11-01-done/renders/cut_v3.mp4", "2026-11-01-done/renders/cut_v2.mp4",
                     "2026-11-02-live/renders/cut_v1.mp4", "2026-11-01-done/final/cut.mp4", "2026-11-01-done/source/take.mov"):
            self.assertTrue((self.media / "RikGPT" / keep).exists(), keep)

    def test_a_hyperframes_project_inside_work_is_listed_as_kept_not_as_going(self):
        hf = self.media / "RikGPT/2026-11-01-done/work/film/.hyperframes"
        hf.mkdir(parents=True)
        rows = self.policy.t_media_work(self.tiers.entry)
        e = next(e for e in rows if e["label"] == "RikGPT/2026-11-01-done/work")
        self.assertIn(".hyperframes", e["skip"] or "")
        self.assertEqual(e["bytes"], 0)

    def test_a_round_with_prose_slashes_does_not_break_the_check(self):
        (self.desk / "rounds/b2-r1.json").write_text(json.dumps({"lede": "Decide: B and C / " + "x" * 300 + " / plan.md"}))
        self.assertTrue(self.policy.desk_live())


class Power(GuardBox):
    def test_real_pmset_reads(self):
        pw = machine.power()
        self.assertIn(pw["source"], ("ac", "battery", "unknown"))

    def test_battery_warns_while_renders_are_queued_or_it_is_low_and_never_refuses(self):
        c = {**CFG, "battery_warn_pct": 30}
        self.assertEqual(machine.power_warnings({"source": "ac", "pct": 5}, True, c), [])
        self.assertEqual(machine.power_warnings({"source": "battery", "pct": 80}, False, c), [])
        self.assertIn("on battery 80%", machine.power_warnings({"source": "battery", "pct": 80}, True, c)[0])
        self.assertIn("on battery 12%", machine.power_warnings({"source": "battery", "pct": 12}, False, c)[0])
        r = self.g("can-start", "heavy", extra={"DISK_GUARD_FAKE_POWER": "battery,12"})
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("on battery 12%", r.stdout)

    def test_the_tick_line_says_on_battery(self):
        r = subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), "tick"], capture_output=True, text=True,
                           env={**os.environ, **QUIET, **self.env, "DISK_GUARD_FAKE_POWER": "battery,41"}, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ON BATTERY 41%", (self.box / "state/status").read_text())


class IdleSlot(GuardBox):
    def test_an_empty_slot_with_waiting_jobs_shows_in_the_line_and_clears_when_one_runs(self):
        owner = subprocess.Popen(["sleep", "30"])
        try:
            t = self.ticket(owner.pid, label="gmp|EP41 S2|segment mix")
            st = self.box / "state/idle_slot.json"
            st.write_text(json.dumps({"since": time.time() - 300, "reason": "load 88.5 >= 12", "reason_t": time.time()}))
            env = {**os.environ, **QUIET, **self.env}
            subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), "tick"], env=env, timeout=30, check=True)
            line = (self.box / "state/status").read_text()
            self.assertIn("NOTHING RENDERING for 5 min (load 88.5 >= 12)", line)
            t.write_text(t.read_text().replace("state=waiting", "state=running"))
            subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), "tick"], env=env, timeout=30, check=True)
            self.assertNotIn("NOTHING RENDERING", (self.box / "state/status").read_text())
            self.assertFalse(st.exists())
        finally:
            owner.kill()


class GrowthFinder(GuardBox):
    """3 Dec 2026: when disk falls fast the guard names the largest recently changed file and who holds it open. It only
    looks: every test checks the file is still there, untouched."""
    def setUp(self):
        super().setUp()
        import growth
        self.growth = growth
        self.root = self.box / "docs"
        self.root.mkdir()
        self.big = self.root / "out.txt"
        self.big.write_bytes(b"x" * 3_000_000)
        self.mid = self.root / "mid.txt"
        self.mid.write_bytes(b"x" * 2_000_000)
        self.old = self.root / "old.bin"
        self.old.write_bytes(b"x" * 9_000_000)
        os.utime(self.old, (time.time() - 3600, time.time() - 3600))
        (self.root / "tiny.txt").write_bytes(b"x" * 100)
        self.cfg_gr = {**CFG, "growth_roots": [str(self.root)], "growth_min_mb": 1, "growth_budget_s": 10,
                       "jump_window_min": 10}
        self.holder = subprocess.Popen([sys.executable, "-c",
                                        "import sys,time; f=open(sys.argv[1],'ab'); print('ready',flush=True); time.sleep(60)",
                                        str(self.big)], stdout=subprocess.PIPE, text=True)
        self.holder.stdout.readline()

    def tearDown(self):
        self.holder.kill()
        self.holder.wait()
        self.holder.stdout.close()
        super().tearDown()

    def test_scan_names_the_largest_recent_file_and_the_process_holding_it(self):
        g = self.growth.scan(self.cfg_gr)
        self.assertEqual([f["path"] for f in g["files"]], [str(self.big), str(self.mid)])
        top = g["files"][0]
        self.assertIn(self.holder.pid, [h["pid"] for h in top["holders"]])
        self.assertEqual(g["files"][1]["holders"], [])
        said = self.growth.text(g)
        self.assertIn("out.txt", said)
        self.assertIn(f"pid {self.holder.pid}", said)
        self.assertIn("+1 more", said)
        self.assertFalse(g["timed_out"])

    def test_the_holders_session_is_named_when_it_sits_under_a_known_session(self):
        me = os.getpid()
        row = {"pid": me, "title": "runaway loop thread"}
        self.assertEqual(self.growth.owner_session(self.holder.pid, [row]), "runaway loop thread")
        self.assertIsNone(self.growth.owner_session(self.holder.pid, [{"pid": 1999999, "title": "other"}]))

    def test_nothing_found_says_so_and_a_vanished_file_drops_out(self):
        g = self.growth.scan({**self.cfg_gr, "growth_min_mb": 100})
        self.assertEqual(g["files"], [])
        self.assertIn("no file over 100 MB changed", self.growth.text(g))
        g = self.growth.scan(self.cfg_gr)
        self.mid.unlink()
        self.big.unlink()
        self.assertIsNone(self.growth.carry(g, self.cfg_gr))
        stale = {**g, "t": time.time() - 3 * 3600}
        self.assertIsNone(self.growth.carry(stale, self.cfg_gr))

    def test_the_second_scan_says_how_much_the_file_grew(self):
        first = self.growth.scan(self.cfg_gr)
        first["t"] -= 120
        with self.big.open("ab") as fh:
            fh.write(b"y" * 30_000_000)
        again = self.growth.scan(self.cfg_gr, prev=first)
        top = again["files"][0]
        self.assertGreater(top["grew_gb"], 0)
        self.assertGreaterEqual(top["since_s"], 120)
        self.assertIn("in 2 min", self.growth.text(again))

    def _check(self, free, with_history=True):
        if with_history:
            row = {"t": int(time.time()) - 300, "free_gb": 40.0, "swap_gb": 5.0, "pressure": 1, "queue_active": False,
                   "groups": {}}
            (self.box / "state/history.jsonl").write_text(json.dumps(row) + "\n")
        self.cfg.write_text(json.dumps(self.cfg_gr))
        env = {**os.environ, **QUIET, **self.env, "DISK_GUARD_FAKE_FREE_GB": str(free)}
        return subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), "check"], capture_output=True,
                              text=True, env=env, timeout=120)

    def test_a_fast_disk_drop_puts_the_file_in_the_notification_the_status_line_and_status_json(self):
        r = self._check(free=10)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Memory or disk is moving fast", r.stdout)
        self.assertIn("out.txt", r.stdout.split("Memory or disk is moving fast")[1].split("\n")[0])
        doc = json.loads((self.box / "state/status.json").read_text())
        self.assertEqual(Path(doc["growth"]["files"][0]["path"]).name, "out.txt")
        self.assertIn(self.holder.pid, [h["pid"] for h in doc["growth"]["files"][0]["holders"]])
        line = (self.box / "state/status").read_text()
        self.assertIn("DISK FALLING", line)
        self.assertIn("out.txt", line)
        self.assertIn(f"pid {self.holder.pid}", line)
        # the 20 s tick keeps showing it, and a quiet check right after (no new drop) keeps it too
        env = {**os.environ, **QUIET, **self.env, "DISK_GUARD_FAKE_FREE_GB": "10"}
        subprocess.run([sys.executable, "-B", str(GUARD / "disk_guard.py"), "tick"], env=env, timeout=60, check=True)
        self.assertIn("out.txt", (self.box / "state/status").read_text())
        # notify-only: nothing was deleted, truncated or stopped
        self.assertEqual(self.big.stat().st_size, 3_000_000)
        self.assertEqual(self.mid.stat().st_size, 2_000_000)
        self.assertEqual(self.old.stat().st_size, 9_000_000)
        self.assertIsNone(self.holder.poll())

    def test_no_drop_means_no_scan(self):
        r = self._check(free=40.0)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads((self.box / "state/status.json").read_text())
        self.assertIsNone(doc.get("growth"))
        self.assertNotIn("DISK FALLING", (self.box / "state/status").read_text())

    def test_the_module_cannot_delete_anything(self):
        src = (GUARD / "growth.py").read_text()
        for word in ("unlink", "rmtree", "os.remove", "os.truncate", "kill(", "send_signal", "-delete", "-exec", "rename"):
            self.assertNotIn(word, src.replace("proc.kill()", "").replace("killed", ""), word)


class LiveMount(unittest.TestCase):
    def test_a_drive_mounted_under_a_numbered_name_counts_as_mounted(self):
        self.assertIsNone(disk_guard.mounted_path("/Volumes/no-such-drive-27nov"))
        self.assertEqual(disk_guard.mounted_path("/"), "/")


if __name__ == "__main__":
    unittest.main(verbosity=1)
