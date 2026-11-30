"""Test-only fixture control; never part of the owner callable server."""
import json
import os
import select
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import callable_server


class FixtureHandler(callable_server.Handler):
    def do_POST(self):
        if self.path != "/_fixture":
            return super().do_POST()
        self.parse_deadline.cancel()
        if self.server.provider != "fixture":
            return self.reply(404, {"error": "not-found"})
        if self.headers.get("Authorization") != "Bearer " + self.server.token:
            return self.reply(401, {"error": "unauthorized"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 128:
                raise ValueError()
            value = json.loads(self.rfile.read(size))
            if not isinstance(value, dict) or set(value) - {"status", "delaySeconds", "delayOnce", "events"}:
                raise ValueError()
            if "status" in value:
                if value["status"] not in ("clocked_in", "clocked_out", "unknown", "error"):
                    raise ValueError()
                (self.server.root / "clock.json").write_text(json.dumps({"status": value["status"]}))
            if "delaySeconds" in value:
                if type(value["delaySeconds"]) is not int or not 0 <= value["delaySeconds"] <= 10:
                    raise ValueError()
                if "delayOnce" in value and type(value["delayOnce"]) is not bool:
                    raise ValueError()
                scenario = {"delaySeconds": value["delaySeconds"]}
                if "delayOnce" in value:
                    scenario["delayOnce"] = value["delayOnce"]
                (self.server.root / "scenario.json").write_text(json.dumps(scenario))
                (self.server.root / "delay.consumed").unlink(missing_ok=True)
            if value.get("events") is True:
                raw = (self.server.root / "events.jsonl").read_bytes()
                if len(raw) > 32768:
                    raise ValueError()
                return self.reply(200, {"events": [json.loads(line) for line in raw.splitlines()]})
            return self.reply(200, {"success": True})
        except (ValueError, OSError, TypeError):
            return self.reply(400, {"error": "invalid-fixture-control"})


if __name__ == "__main__":
    # A separate, unchanged production CLI serves the boundary regressions.
    # Fixture control stays on the test server and is never added to that CLI.
    boundary_port = os.environ.get("ORWELL_BOUNDARY_PORT")
    boundary = None
    try:
        if boundary_port:
            args = sys.argv[1:]
            args[args.index("--port") + 1] = boundary_port
            boundary = subprocess.Popen([sys.executable, "-B", str(callable_server.SCRIPTS / "callable_server.py"), *args],
                                        stdout=subprocess.PIPE, stderr=sys.stderr, text=True)
            assert boundary.stdout is not None
            if not select.select([boundary.stdout], [], [], 5)[0]:
                raise RuntimeError("Production boundary CLI readiness deadline")
            if not json.loads(boundary.stdout.readline())["ready"]:
                raise RuntimeError("Production boundary CLI not ready")
            print(json.dumps({"boundary_ready": True, "port": int(boundary_port)}), flush=True)
        callable_server.Handler = FixtureHandler
        callable_server.main()
    finally:
        if boundary is not None:
            boundary.terminate()
            boundary.wait(timeout=5)
            if boundary.stdout is not None:
                boundary.stdout.close()
