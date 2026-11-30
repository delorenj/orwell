"""HTTP boundary regressions against the REAL callable_server entrypoint.

INFR-184 adversarial review findings:
- P1: a serialized queued action launched after its caller deadline expired.
- P2: empty-first Transfer-Encoding + later chunked bypassed framing refusal.

No mocks: every probe drives scripts/callable_server.py as a subprocess with the
inert fixture provider, disposable state, and raw sockets.
"""
import http.client
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO = Path(__file__).resolve().parents[1]
TOKEN = "infr184_boundary_fixture_only_00000002"


class RealServerFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"])
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / ".orwell-fixture").write_text("disposable-orwell-fixture-v1\n")
        (self.root / "outputs").mkdir()
        (self.root / "clock.json").write_text('{"status":"clocked_out"}')
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        home = self.root.parent / (self.root.name + "-home")
        home.mkdir(mode=0o700)
        self.addCleanup(home.rmdir)
        env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(self.root),
               "ORWELL_CALL_TOKEN": TOKEN}
        self.server = subprocess.Popen(
            [sys.executable, "-B", str(REPO / "scripts/callable_server.py"),
             "--port", str(self.port), "--state-root", str(self.root), "--provider", "fixture"],
            env=env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self._stop)
        assert self.server.stdout is not None
        self.assertTrue(select.select([self.server.stdout], [], [], 5)[0], "server readiness deadline")
        ready = json.loads(self.server.stdout.readline())
        self.assertTrue(ready["ready"])

    def _stop(self):
        self.server.terminate()
        self.server.communicate(timeout=5)
        assert self.server.stdout is not None and self.server.stderr is not None
        self.server.stdout.close()
        self.server.stderr.close()

    def wait_for_login(self):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if any(e["event"] == "fake-login-no-credentials" for e in self.provider_events()):
                return
            time.sleep(0.01)
        self.fail("occupying request did not enter fixture provider")

    def post(self, operation, timeout_seconds, client_timeout=20):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=client_timeout)
        connection.request("POST", "/v1/clock",
                           json.dumps({"version": 1, "operation": operation,
                                       "timeoutSeconds": timeout_seconds}),
                           {"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN,
                            "X-Orwell-Deadline-Ns": str(time.monotonic_ns() + (timeout_seconds + 3) * 10**9)})
        response = connection.getresponse()
        status = response.status
        response.read()
        connection.close()
        return status

    def raw(self, request_bytes):
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(request_bytes)
            chunks = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                chunks.append(data)
        raw = b"".join(chunks)
        status = int(raw.split(b" ", 2)[1])
        return status, raw

    def clock_status(self):
        return json.loads((self.root / "clock.json").read_text())["status"]

    def provider_events(self):
        events = self.root / "events.jsonl"
        if not events.exists():
            return []
        return [json.loads(line) for line in events.read_text().splitlines() if line.strip()]


class QueuedDeadlineTest(RealServerFixture):
    def test_queued_action_never_launches_after_caller_deadline(self):
        # First provider call occupies the serialized owner for ~6s (delayOnce);
        # the queued action itself runs at full speed once (wrongly) launched.
        (self.root / "scenario.json").write_text('{"delaySeconds":6,"delayOnce":true}')
        results = {}

        def occupy():
            results["state"] = self.post("state", 10)

        occupier = threading.Thread(target=occupy)
        occupier.start()
        self.wait_for_login()  # request 1 owns the server before request 2 enters the backlog
        # Caller budget is stamped before connect: timeoutSeconds + 3 = ~4s.
        # Server frees at ~6s. Old code launched the action; fix must refuse.
        results["queued"] = self.post("in", 1, client_timeout=15)
        occupier.join(timeout=15)

        self.assertEqual(results["state"], 200, "in-flight operation must complete per contract")
        self.assertEqual(results["queued"], 504, "caller-expired queued request must be refused")
        self.assertEqual(self.clock_status(), "clocked_out")
        clicks = [e for e in self.provider_events() if e["event"] == "fake-click:clock in"]
        self.assertEqual(clicks, [], "no post-timeout click may ever execute")

    def test_queue_wait_cannot_reset_full_provider_budget(self):
        # Caller still has ~9s left at acceptance, but the 3s queue allowance
        # has expired. Reserving the full 10s provider timeout must fail closed.
        (self.root / "scenario.json").write_text('{"delaySeconds":4,"delayOnce":true}')
        results = {}
        occupier = threading.Thread(target=lambda: results.update(state=self.post("state", 10)))
        occupier.start()
        self.wait_for_login()
        results["queued"] = self.post("in", 10)
        occupier.join(timeout=15)
        self.assertFalse(occupier.is_alive())
        self.assertEqual((results["state"], results["queued"]), (200, 504))
        self.assertEqual(self.clock_status(), "clocked_out")
        self.assertEqual(sum(e["event"] == "fake-login-no-credentials" for e in self.provider_events()), 1)

    def test_queued_action_within_deadline_still_serves(self):
        # Occupancy shorter than the 3s admission allowance: queued work is legitimate.
        (self.root / "scenario.json").write_text('{"delaySeconds":1,"delayOnce":true}')
        results = {}

        def occupy():
            results["state"] = self.post("state", 10)

        occupier = threading.Thread(target=occupy)
        occupier.start()
        self.wait_for_login()
        results["queued"] = self.post("in", 10, client_timeout=15)
        occupier.join(timeout=15)
        self.assertEqual((results["state"], results["queued"]), (200, 200))
        self.assertEqual(self.clock_status(), "clocked_in")


class HttpFramingTest(RealServerFixture):
    def request_head(self, extra_headers, body=b'{"version":1,"operation":"state","timeoutSeconds":3}',
                     deadline_headers=None):
        if deadline_headers is None:
            deadline_headers = [b"X-Orwell-Deadline-Ns: " + str(time.monotonic_ns() + 6 * 10**9).encode()]
        lines = [b"POST /v1/clock HTTP/1.1", b"Host: 127.0.0.1",
                 b"Authorization: Bearer " + TOKEN.encode(),
                 b"Content-Type: application/json"] + deadline_headers + extra_headers
        return b"\r\n".join(lines) + b"\r\n\r\n" + body

    def test_transfer_encoding_variants_all_rejected_without_provider(self):
        body = b'{"version":1,"operation":"in","timeoutSeconds":3}'
        variants = {
            "empty-only": [b"Transfer-Encoding:", b"Content-Length: " + str(len(body)).encode()],
            "empty-then-chunked": [b"Transfer-Encoding:", b"Transfer-Encoding: chunked",
                                   b"Content-Length: " + str(len(body)).encode()],
            "chunked-only": [b"Transfer-Encoding: chunked",
                             b"Content-Length: " + str(len(body)).encode()],
            "chunked-then-empty": [b"Transfer-Encoding: chunked", b"Transfer-Encoding:",
                                   b"Content-Length: " + str(len(body)).encode()],
            "identity-named": [b"Transfer-Encoding: identity",
                               b"Content-Length: " + str(len(body)).encode()],
        }
        for label, headers in variants.items():
            with self.subTest(variant=label):
                before = len(self.provider_events())
                status, _raw = self.raw(self.request_head(headers, body))
                self.assertEqual(status, 400)
                self.assertEqual(len(self.provider_events()), before,
                                 "framing rejection must never launch a provider")
        self.assertEqual(self.clock_status(), "clocked_out")

    def test_duplicate_authorization_rejected(self):
        body = b'{"version":1,"operation":"state","timeoutSeconds":3}'
        lines = [b"POST /v1/clock HTTP/1.1", b"Host: 127.0.0.1",
                 b"Authorization: Bearer " + TOKEN.encode(),
                 b"Authorization: Bearer invalid-second",
                 b"Content-Type: application/json",
                 b"Content-Length: " + str(len(body)).encode()]
        before = len(self.provider_events())
        status, _raw = self.raw(b"\r\n".join(lines) + b"\r\n\r\n" + body)
        self.assertEqual(status, 400)
        self.assertEqual(len(self.provider_events()), before)

    def test_deadline_missing_duplicate_invalid_expired_or_overlong_never_launches(self):
        body = b'{"version":1,"operation":"in","timeoutSeconds":3}'
        now = time.monotonic_ns()
        header = lambda ns: b"X-Orwell-Deadline-Ns: " + str(ns).encode()
        cases = [([], 400), ([b"X-Orwell-Deadline-Ns:"], 400),
                 ([b"X-Orwell-Deadline-Ns: nan"], 400),
                 ([header(now + 6 * 10**9)] * 2, 400),
                 ([header(now - 10**9)], 504),
                 ([header(now + 60 * 10**9)], 400)]
        for headers, expected in cases:
            with self.subTest(headers=headers):
                status, _ = self.raw(self.request_head(
                    [b"Content-Length: " + str(len(body)).encode()], body, headers))
                self.assertEqual(status, expected)
                self.assertEqual(self.provider_events(), [])
        self.assertEqual(self.clock_status(), "clocked_out")

    def test_malformed_lines_cannot_hide_transfer_encoding_or_duplicates(self):
        body = b'{"version":1,"operation":"in","timeoutSeconds":2}'
        variants = [
            [b"Transfer-Encoding : chunked"],
            [b"Transfer-Encoding\t: chunked"],
            [b"Broken-Header", b"Transfer-Encoding: chunked"],
            [b"X-Invalid : value", b"Transfer-Encoding: chunked"],
            [b"Broken-Header", b"X-Orwell-Deadline-Ns: 0"],
            [b"Broken-Header", b"Authorization: Bearer invalid"],
        ]
        for headers in variants:
            with self.subTest(headers=headers):
                # Every mandatory header is before the malformed suffix.
                status, _ = self.raw(self.request_head(
                    [b"Content-Length: " + str(len(body)).encode(), *headers], body,
                    [b"X-Orwell-Deadline-Ns: " + str(time.monotonic_ns() + 5 * 10**9).encode()]))
                self.assertEqual(status, 400)
                self.assertEqual(self.provider_events(), [])
                self.assertEqual(self.clock_status(), "clocked_out")

    def test_obs_fold_controls_and_non_token_names_refused_before_body(self):
        variants = [b" folded", b"\tfolded", b"Bad(Name): value", b": empty-name",
                    b"X-Bare-LF: value\nX-Next: value"]
        variants += [b"X-Control: a" + bytes([byte]) + b"b" for byte in [*range(32), 127, 128, 255]]
        for header in variants:
            with self.subTest(header=header):
                # Withhold the declared body: syntax must be refused before read().
                status, _ = self.raw(self.request_head([b"Content-Length: 49", header], b""))
                self.assertEqual(status, 400)
                self.assertEqual(self.provider_events(), [])
        self.assertEqual(self.clock_status(), "clocked_out")

    def test_well_formed_request_still_serves(self):
        body = b'{"version":1,"operation":"state","timeoutSeconds":3}'
        status, _raw = self.raw(self.request_head([b"Content-Length: " + str(len(body)).encode()]))
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
