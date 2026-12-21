import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cavi_mcp_core import owned_exec, processes, supervision

from godot_mcp import process
from godot_mcp.process import CleanupUnverified

SPAWN = (
    "import subprocess,sys,time; "
    'p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); '
    'open(sys.argv[1],"w").write(str(p.pid)); time.sleep(60)'
)


def gone(pid):
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


class RunTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def test_timeout_terminates_the_child_process_group(self):
        pidfile = self.root / "pid"
        with self.assertRaisesRegex(RuntimeError, "slow failed"):
            process.run([sys.executable, "-c", SPAWN, pidfile], 1, self.root, "slow")
        self.assertTrue(gone(int(pidfile.read_text())), "child survived the timeout")

    def test_failure_keeps_stdout_stderr_and_exit_code(self):
        code = 'import sys; print("out"); print("err", file=sys.stderr); sys.exit(7)'
        with self.assertRaisesRegex(RuntimeError, "exited with 7: err"):
            process.run([sys.executable, "-c", code], 5, self.root, "failed")
        self.assertEqual((self.root / "failed.stdout").read_text(), "out\n")
        self.assertEqual((self.root / "failed.stderr").read_text(), "err\n")
        record = json.loads((self.root / "failed.json").read_text())
        self.assertEqual(record["exit_code"], 7)
        self.assertEqual(process.failure(self.root, ("failed",)), "err")

    def test_godot_errors_fail_even_when_godot_exits_normally(self):
        code = (
            'print("ERROR: Clip not found: Run"); print("ERROR: Clip not found: Run")'
        )
        with self.assertRaisesRegex(
            RuntimeError, "^Godot reported ERROR: Clip not found: Run$"
        ):
            process.run_godot([sys.executable, "-c", code], 5, self.root, "godot")
        self.assertEqual(
            process.failure(self.root, ("godot",)), "ERROR: Clip not found: Run"
        )

    def test_godot_errors_stop_a_process_that_keeps_running(self):
        log = self.root / "engine.log"
        log.write_text("ERROR: Clip not found: Run\n")
        with self.assertRaisesRegex(
            RuntimeError, "Godot reported ERROR: Clip not found"
        ):
            process.run_godot(["tail", "-f", log], 4, self.root, "godot")
        record = json.loads((self.root / "godot.json").read_text())
        self.assertEqual(record["error"], "Process execution cancelled")
        self.assertIsNone(record["cleanup_error"])
        self.assertTrue(gone(record["pid"]))

    def test_uncertain_cleanup_wins_over_a_failed_evidence_write(self):
        result = {
            "pid": 1,
            "exit_code": 0,
            "error": None,
            "cleanup_error": "census failed",
            "peak_rss_kib": 0,
            "seconds": 0,
        }
        with (
            patch("godot_mcp.process.supervision.run_group", return_value=result),
            patch("godot_mcp.process.journal.write_json", side_effect=OSError("full")),
            self.assertRaisesRegex(CleanupUnverified, "census failed"),
        ):
            process.run([sys.executable, "-c", ""], 5, self.root, "child")


class BrowserTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.profile = self.root / "profile"
        self.profile.mkdir()
        (self.profile / "DevToolsActivePort").write_text("1234\n")
        self.sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]

    def test_missing_initial_identity_still_reaps_the_browser(self):
        with (
            patch("godot_mcp.process.processes.inspect", return_value=None),
            self.assertRaises(CleanupUnverified),
        ):
            process.run_with_browser(
                self.sleeper, self.root, lambda port: None, self.root
            )
        info = json.loads((self.root / "browser-process.json").read_text())
        self.assertTrue(gone(info["pid"]))
        self.assertIsNotNone(info["cleanup_error"])

    def test_browser_family_is_registered_sampled_and_reaped(self):
        def task(port):
            self.assertEqual(port, 1234)
            time.sleep(0.3)

        with patch(
            "godot_mcp.process.owned_exec.command", wraps=owned_exec.command
        ) as gate:
            process.run_with_browser(self.sleeper, self.profile, task, self.root)
        self.assertTrue(gate.called)
        info = json.loads((self.root / "browser-process.json").read_text())
        self.assertIsNone(info["cleanup_error"])
        self.assertTrue(info["identity"]["birth"])
        self.assertTrue(info["known"])
        self.assertTrue(gone(info["pid"]))


class CoreOwnerTests(unittest.TestCase):
    def supervise(self, code, *args):
        if os.environ.get("CAVI_MCP_PROCESS_OWNER"):
            self.skipTest("An existing process owner cannot be replaced")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        evidence = root / "evidence"
        evidence.mkdir()
        result = supervision.run(
            [sys.executable, "-c", code, str(evidence), *args],
            cwd=str(Path.cwd()),
            env=dict(os.environ),
            directory=root / "owner",
            max_seconds=20,
            max_rss_kib=1048576,
            minimum_available_kib=0,
        )
        self.assertEqual(result["exit_code"], 0, result)
        self.assertIsNone(result["error"], result)
        self.assertIsNone(result["cleanup_error"], result)
        return root, evidence, list((root / "owner" / "records").glob("*.json"))

    def test_browser_registers_with_the_core_owner_and_is_retired(self):
        profile = tempfile.TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        (Path(profile.name) / "DevToolsActivePort").write_text("1234\n")
        code = (
            "import sys,time; from pathlib import Path; "
            "from godot_mcp.process import run_with_browser; "
            'run_with_browser([sys.executable,"-c","import time;time.sleep(60)"], '
            "Path(sys.argv[2]), lambda port: time.sleep(.3), Path(sys.argv[1]))"
        )
        _, _, records = self.supervise(code, profile.name)
        self.assertGreaterEqual(len(records), 2)
        for record in records:
            row = json.loads(record.read_text())
            self.assertIsNone(processes.inspect(row["request"]["pid"]))

    def test_subprocesses_respect_an_existing_core_owner(self):
        code = (
            "import sys; from pathlib import Path; from godot_mcp.process import run; "
            'run([sys.executable,"-c","print(123)"], 5, Path(sys.argv[1]), "child")'
        )
        _, evidence, records = self.supervise(code)
        self.assertEqual((evidence / "child.stdout").read_text(), "123\n")
        self.assertGreaterEqual(len(records), 2)
