"""Secret-free local node/native-default regression, using only disposable fake providers."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="orwell-local-", dir=os.environ["TMPDIR"]) as temp:
        root = Path(temp).resolve()
        (root / "outputs").mkdir()
        (root / ".orwell-fixture").write_text("disposable-orwell-fixture-v1\n")
        (root / "clock.json").write_text('{"status":"clocked_out"}')
        (root / "scripts").mkdir()
        for name in ("03_clock_action.py", "04_clock_state.py", "clock_state.py", "browser_provider.py", "fixture_browser.py"):
            shutil.copyfile(REPO / "scripts" / name, root / "scripts" / name)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {"HOME": str(root / "home"), "TMPDIR": str(root), "PATH": "/usr/bin:/bin",
               "ORWELL_CALL_TOKEN": "infr184_disposable_fixture_only_00000001", "ORWELL_CALL_PORT": str(port)}
        with subprocess.Popen([sys.executable, "-B", str(REPO / "scripts/callable_server.py"),
                               "--port", str(port), "--state-root", str(root), "--provider", "fixture"],
                              env=env, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as server:
            try:
                assert server.stdout is not None
                ready = json.loads(server.stdout.readline())
                assert ready["ready"] and ready["provider"] == "fixture"
                # Resolve Node from the caller before removing inherited PATH/config/environment.
                node = shutil.which("node")
                assert node is not None
                result = subprocess.run([node, str(REPO / "tests/callable_harness.cjs"), str(root), str(REPO), sys.executable],
                                        env=env, cwd=root, timeout=30, text=True, capture_output=True)
                print(result.stdout, end="")
                print(result.stderr, file=sys.stderr, end="")
                if result.returncode:
                    raise RuntimeError("Local callable/native-default regression failed")
            finally:
                server.terminate()
                server.wait(timeout=5)


if __name__ == "__main__":
    main()
