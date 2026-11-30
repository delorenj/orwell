import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from callable_server import run_operation, validate_request


class CallableContractTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"])
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / ".orwell-fixture").write_text("disposable-orwell-fixture-v1\n")
        (self.root / "outputs").mkdir()
        (self.root / "clock.json").write_text('{"status":"clocked_out"}')

    def call(self, operation="state", timeout=3):
        return run_operation(validate_request({"version": 1, "operation": operation,
                                              "timeoutSeconds": timeout}), self.root, "fixture")

    def test_real_action_state_scripts_use_fake_page_boundary(self):
        self.assertEqual(self.call()["state"]["derived_status"], "clocked_out")
        self.assertTrue(self.call("in")["success"])
        self.assertEqual(self.call()["state"]["derived_status"], "clocked_in")
        self.call("in")
        self.call("out")
        self.assertEqual(self.call()["state"]["derived_status"], "clocked_out")
        events = (self.root / "events.jsonl").read_text()
        self.assertEqual(events.count('fake-click:clock in'), 1)
        self.assertEqual(events.count('fake-click:clock out'), 1)
        self.assertIn("fake-login-no-credentials", events)

    def test_request_is_fixed_and_bounded(self):
        valid = {"version": 1, "operation": "state", "timeoutSeconds": 1}
        cases = [{**valid, k: v} for k, v in [
            ("command", "id"), ("repoPath", "/"), ("pythonPath", "/bin/sh"),
            ("env", {}), ("operation", "in; id"), ("version", True),
            ("timeoutSeconds", 0), ("timeoutSeconds", 601),
            ("timeoutSeconds", True), ("timeoutSeconds", 1.5),
        ]]
        for case in [None, [], {}, *cases]:
            with self.subTest(case=case), self.assertRaises(ValueError):
                validate_request(case)

    def test_timeouts_kill_provider_before_click(self):
        (self.root / "scenario.json").write_text('{"delaySeconds": 3}')
        with self.assertRaises(TimeoutError):
            self.call("in", 1)
        self.assertEqual(json.loads((self.root / "clock.json").read_text())["status"], "clocked_out")
        self.assertNotIn("fake-click", (self.root / "events.jsonl").read_text())

    def test_unknown_and_malformed_clock_state_cannot_click(self):
        for status in ("unknown", "error"):
            (self.root / "clock.json").write_text(json.dumps({"status": status}))
            with self.assertRaises(RuntimeError):
                self.call("in")
        self.assertNotIn("fake-click", (self.root / "events.jsonl").read_text())

    def test_fixture_requires_confined_root_and_never_loads_auth(self):
        # Docker staging adds poison auth/browser modules; this unit checks root refusal.
        (self.root / ".orwell-fixture").unlink()
        with self.assertRaises(RuntimeError):
            self.call()
        (self.root / ".orwell-fixture").write_text("disposable-orwell-fixture-v1\n")
        (self.root / "clock.json").unlink()
        (self.root / "clock.json").symlink_to(self.root / ".orwell-fixture")
        with self.assertRaises(RuntimeError):
            self.call()

    def test_provider_output_limit_and_group_cleanup(self):
        import callable_server
        from unittest.mock import patch
        for channel in ("stdout", "stderr"):
            (self.root / "04_clock_state.py").write_text(
                f"import sys\nsys.{channel}.write('x' * 70000)\nsys.{channel}.flush()\n")
            with patch.object(callable_server, "SCRIPTS", self.root):
                with self.assertRaisesRegex(ValueError, "provider-output-limit"):
                    self.call()

    def test_timeout_kills_descendant_process_group(self):
        import callable_server
        from unittest.mock import patch
        (self.root / "04_clock_state.py").write_text(
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', \"import time; from pathlib import Path; time.sleep(1.5); Path('escaped-child').write_text('bad')\"])\n"
            "from pathlib import Path\nPath('child.pid').write_text(str(child.pid))\ntime.sleep(5)\n")
        with patch.object(callable_server, "SCRIPTS", self.root):
            with self.assertRaises(TimeoutError):
                self.call(timeout=1)
        import time
        time.sleep(0.7)
        self.assertTrue((self.root / "child.pid").exists())
        self.assertFalse((self.root / "escaped-child").exists())

    def test_native_adapter_delegates_without_real_auth_or_browser(self):
        import asyncio
        import types
        from unittest.mock import AsyncMock, Mock, patch
        import browser_provider
        auth = types.ModuleType("auth")
        auth.log_in = AsyncMock()
        auth.navigate_to_timesheet = AsyncMock()
        camoufox = types.ModuleType("camoufox.async_api")
        camoufox.AsyncCamoufox = Mock(return_value="inert-native-browser")
        with patch.dict(sys.modules, {"auth": auth, "camoufox.async_api": camoufox}), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(browser_provider.AsyncCamoufox(headless=True, humanize=True), "inert-native-browser")
            camoufox.AsyncCamoufox.assert_called_once_with(headless=True, humanize=True)
            page = object()
            asyncio.run(browser_provider.log_in(page))
            asyncio.run(browser_provider.navigate_to_timesheet(page))
            auth.log_in.assert_awaited_once_with(page)
            auth.navigate_to_timesheet.assert_awaited_once_with(page)

    def test_browser_default_is_native_without_importing_auth(self):
        code = "import sys; sys.path.insert(0, sys.argv[1]); import browser_provider; assert 'auth' not in sys.modules; assert 'camoufox' not in sys.modules; print('lazy-native-default')"
        result = subprocess.run([sys.executable, "-I", "-c", code, str(SCRIPTS)], cwd=self.root,
                                env={"HOME": str(self.root), "PATH": "/usr/bin:/bin"},
                                check=True, capture_output=True, text=True, timeout=3)
        self.assertEqual(result.stdout.strip(), "lazy-native-default")


if __name__ == "__main__":
    unittest.main()
