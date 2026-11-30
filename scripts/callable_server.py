"""Fixed Orwell HTTP adapter. Not installed; start explicitly under the source owner."""
import argparse
import hmac
import json
import os
from pathlib import Path
import re
import selectors
import socket
import signal
import subprocess
import sys
import time
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BufferedIOBase

SCRIPTS = Path(__file__).resolve().parent
MAX_BYTES = 65536
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,128}\Z")
DEADLINE_HEADER = "X-Orwell-Deadline-Ns"


def validate_request(value):
    if not isinstance(value, dict) or set(value) != {"version", "operation", "timeoutSeconds"}:
        raise ValueError("invalid-request")
    if type(value["version"]) is not int or value["version"] != 1:
        raise ValueError("invalid-version")
    if value["operation"] not in ("state", "in", "out") or not isinstance(value["operation"], str):
        raise ValueError("invalid-operation")
    timeout = value["timeoutSeconds"]
    if type(timeout) is not int or not 1 <= timeout <= 600:
        raise ValueError("invalid-timeout")
    return value


def run_operation(request, root, provider, *, admit_before=None, deadline=None):
    """The caller cannot choose an executable, script, cwd, env, path or arguments."""
    operation = request["operation"]
    script = SCRIPTS / ("04_clock_state.py" if operation == "state" else "03_clock_action.py")
    command = [sys.executable, "-E", "-s", "-B", str(script)]
    if operation != "state":
        command.append(operation)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "TMPDIR": str(root),
           "LANG": "C.UTF-8", "ORWELL_BROWSER_PROVIDER": provider}
    if provider == "fixture":
        env["ORWELL_FIXTURE_ROOT"] = str(root)
    # Native auth remains owner-local; no caller credentials, display or environment is passed.
    started = time.monotonic()
    if admit_before is not None and started >= admit_before:
        raise TimeoutError("queue-deadline")
    provider_deadline = started + request["timeoutSeconds"]
    if deadline is not None:
        provider_deadline = min(provider_deadline, deadline)
    proc = subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    assert proc.stdout is not None and proc.stderr is not None
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    selector = selectors.DefaultSelector()
    try:
        for name in buffers:
            selector.register(getattr(proc, name), selectors.EVENT_READ, name)
        while selector.get_map():
            remaining = provider_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("operation-timeout")
            for key, _mask in selector.select(min(remaining, 0.1)):
                data = os.read(key.fd, 4096)
                if not data:
                    selector.unregister(key.fileobj)
                else:
                    buffers[key.data].extend(data)
                    if sum(map(len, buffers.values())) > MAX_BYTES:
                        raise ValueError("provider-output-limit")
        remaining = provider_deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("operation-timeout")
        proc.wait(timeout=remaining)
        if proc.returncode:
            # Never return provider stdout/stderr (may contain portal/private state on errors).
            raise RuntimeError("provider-failed")
        state = json.loads(buffers["stdout"]) if operation == "state" else None
        return {"version": 1, "operation": operation, "success": True,
                "provider": provider, "state": state}
    finally:
        selector.close()
        # Kill the whole owned process group even if the leader exited with descendants.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        proc.stdout.close()
        proc.stderr.close()


class StrictHeaderReader(BufferedIOBase):
    """Gate raw header lines before the email-backed HTTP parser can drop them."""
    def __init__(self, stream):
        super().__init__()
        self.stream = stream
        self.complete = False

    def readline(self, size: int | None = -1):
        line = self.stream.readline(-1 if size is None else size)
        if line == b"\r\n":
            self.complete = True
        elif not re.fullmatch(rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+:[\x20-\x7e]*\r\n", line):
            # No whitespace in names, colonless lines, obs-fold, controls,
            # non-ASCII values, bare LF/CR or unterminated header blocks.
            raise ValueError("invalid-header-line")
        return line


class Handler(BaseHTTPRequestHandler):
    server: "Server"
    server_version = "OrwellContract/1"

    def setup(self):
        super().setup()
        self.connection.settimeout(2)

    def handle_one_request(self):
        # Absolute parse deadline: inactivity timeout alone permits endless slow-drip headers/body.
        def expire():
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.parse_deadline = threading.Timer(3, expire)
        self.parse_deadline.daemon = True
        self.parse_deadline.start()
        try:
            super().handle_one_request()
        finally:
            self.parse_deadline.cancel()

    def parse_request(self):
        stream = self.rfile
        headers = StrictHeaderReader(stream)
        self.rfile = headers
        try:
            if not super().parse_request():
                return False
            if not headers.complete or self.headers.defects or self.headers.get_payload():
                raise ValueError("invalid-header-block")
            return True
        except ValueError:
            self.reply(400, {"error": "invalid-headers"})
            return False
        finally:
            self.rfile = stream

    def log_message(self, format, *args):
        pass

    def reply(self, status, value):
        body = json.dumps(value, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # An expired caller may already have closed its queued connection.
            pass
        self.close_connection = True

    def do_POST(self):
        try:
            if self.path != "/v1/clock":
                return self.reply(404, {"error": "not-found"})
            auth = self.headers.get_all("Authorization", [])
            if not auth:
                return self.reply(401, {"error": "unauthorized"})
            if len(auth) != 1:
                return self.reply(400, {"error": "duplicate-authorization"})
            if not hmac.compare_digest(auth[0], "Bearer " + self.server.token):
                return self.reply(401, {"error": "unauthorized"})
            # Any Transfer-Encoding occurrence (any value, even empty) is framing
            # this fixed server does not implement; headers.get() would see only
            # the first line, letting an empty first value mask a later chunked.
            if self.headers.get_all("Transfer-Encoding", []):
                return self.reply(400, {"error": "transfer-encoding-refused"})
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not lengths[0].isdigit():
                return self.reply(400, {"error": "invalid-length"})
            length = int(lengths[0])
            if not 0 < length <= 256:
                return self.reply(413, {"error": "request-limit"})
            if self.headers.get("Content-Type") != "application/json":
                return self.reply(415, {"error": "json-required"})
            def unique_pairs(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError("duplicate-key")
                    result[key] = value
                return result
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("short-body")
            request = validate_request(json.loads(raw, object_pairs_hook=unique_pairs))
            deadlines = self.headers.get_all(DEADLINE_HEADER, [])
            if len(deadlines) != 1 or not re.fullmatch(r"[0-9]{1,20}", deadlines[0]):
                return self.reply(400, {"error": "invalid-deadline"})
            deadline_ns = int(deadlines[0])
            remaining_ns = deadline_ns - time.monotonic_ns()
            if remaining_ns > (request["timeoutSeconds"] + 3) * 1_000_000_000:
                return self.reply(400, {"error": "invalid-deadline"})
            self.parse_deadline.cancel()
        except (ValueError, TypeError, TimeoutError):
            return self.reply(400, {"error": "invalid-request"})
        # The client stamps CLOCK_MONOTONIC before connect, not when we accept.
        # Queue + parse may consume only the 3s transport allowance. Reserve the
        # complete provider timeout and 100ms response margin before admission.
        admit_before = deadline_ns / 1_000_000_000 - request["timeoutSeconds"] - 0.1
        if time.monotonic() >= admit_before:
            return self.reply(504, {"error": "queue-deadline"})
        try:
            return self.reply(200, run_operation(request, self.server.root, self.server.provider,
                                                 admit_before=admit_before,
                                                 deadline=deadline_ns / 1_000_000_000 - 0.1))
        except (TimeoutError, subprocess.TimeoutExpired):
            return self.reply(504, {"error": "operation-timeout"})
        except (ValueError, RuntimeError, OSError):
            return self.reply(502, {"error": "provider-failed"})


class Server(HTTPServer):
    root: Path
    provider: str
    token: str
    request_queue_size = 8
    allow_reuse_address = False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--state-root", required=True, type=Path)
    parser.add_argument("--provider", choices=("fixture", "native"), default="fixture")
    parser.add_argument("--enable-native", action="store_true")
    args = parser.parse_args()
    token = os.environ.get("ORWELL_CALL_TOKEN", "")
    root = args.state_root
    if not TOKEN_PATTERN.fullmatch(token) or not 1024 <= args.port <= 65535:
        parser.error("Explicit high port and 32-128 URL-safe token required")
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        parser.error("Existing absolute canonical private state root required")
    if root == SCRIPTS.parent or root == Path.home() or root.stat().st_mode & 0o077:
        parser.error("State root must be private and separate from source/HOME")
    if (root / "outputs").is_symlink() or not (root / "outputs").is_dir():
        parser.error("State root requires a non-link outputs directory")
    if args.provider == "native" and not args.enable_native:
        parser.error("Native provider requires explicit owner enablement")
    if args.provider == "fixture":
        os.environ["ORWELL_FIXTURE_ROOT"] = str(root)
        from fixture_browser import fixture_root
        previous = Path.cwd()
        try:
            os.chdir(root)
            fixture_root()
        finally:
            os.chdir(previous)
    if sys.platform != "linux":
        parser.error("Callable deadlines require Linux same-kernel CLOCK_MONOTONIC clients")
    server = Server(("127.0.0.1", args.port), Handler)
    server.root, server.provider, server.token = root, args.provider, token
    print(json.dumps({"ready": True, "contract": 1, "provider": args.provider}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
