"""Test-only fixture control; never part of the owner callable server."""
import json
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
            if not isinstance(value, dict) or set(value) - {"status", "delaySeconds", "events"}:
                raise ValueError()
            if "status" in value:
                if value["status"] not in ("clocked_in", "clocked_out", "unknown", "error"):
                    raise ValueError()
                (self.server.root / "clock.json").write_text(json.dumps({"status": value["status"]}))
            if "delaySeconds" in value:
                if type(value["delaySeconds"]) is not int or not 0 <= value["delaySeconds"] <= 3:
                    raise ValueError()
                (self.server.root / "scenario.json").write_text(json.dumps({"delaySeconds": value["delaySeconds"]}))
            if value.get("events") is True:
                raw = (self.server.root / "events.jsonl").read_bytes()
                if len(raw) > 32768:
                    raise ValueError()
                return self.reply(200, {"events": [json.loads(line) for line in raw.splitlines()]})
            return self.reply(200, {"success": True})
        except (ValueError, OSError, TypeError):
            return self.reply(400, {"error": "invalid-fixture-control"})


if __name__ == "__main__":
    callable_server.Handler = FixtureHandler
    callable_server.main()
