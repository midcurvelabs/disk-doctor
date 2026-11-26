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

    def test_passes_light_commands_override_and_urls_over_the_limit(self):
        for tool, data in (("Bash", {"command": "ls -la && git status"}),
                           ("Bash", {"command": "ffmpeg -i a.mp4 b.mp4  # guard-ok: Rik said go"}),
                           ("mcp__Claude_Browser__preview_start", {"url": "https://example.com"}),
                           ("Read", {"file_path": "/x"})):
            with self.subTest(data=data):
                self.assertEqual(self.hook(tool, data, FULL).returncode, 0)

    def test_fails_open_on_bad_input(self):
        self.assertEqual(run("hook", extra=FULL, stdin="not json").returncode, 0)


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


if __name__ == "__main__":
    unittest.main(verbosity=1)
