# Orwell callable owner contract (INFR-184 candidate)

**Source-only, pending independent review. No installation, native restart,
workflow edit, schedule change, push, merge or cutover is part of this candidate.**
Owning source: `delorenj/orwell` (`/home/delorenj/code/clockin`), not infra.

## Ownership and scope

The neighbouring abstraction is **Orwell's three clock operations**, not a
host-shell API (`belsky-doctrine`). `state`, `in`, `out` are supported by the
actual Python scripts and by eight enabled active-published Orwell node
instances across four workflows at inspection time. No invented operations,
arbitrary script, executable, argument list, environment, URL, filesystem root,
credential or browser selector is accepted over the wire.

The existing n8n package link resolves to the shared clockin checkout. Its
ignored `dist/` is deployed code: **never build in that checkout**. Preserve the
link, deployed bytes, source scripts, daemon ownership, browser/profile, n8n
supervisor and all clocks until a separately reviewed replacement is qualified.
This adapter does not watch files, start Wax, schedule anything or install a
second service. Parent INFR-184 owns cross-owner coordination/independent review;
INFR-182 owns integration and production gates. Wax is a separate source-owner
lane. No board calls are made from clockin (it has no `.project.json`).

## Wire and configuration

GoF Adapter: `Orwell.execute()` -> `CallableTransport` ->
`POST http://127.0.0.1:<owner-port>/v1/clock` -> `callable_server.py` -> the
**existing** `03_clock_action.py` / `04_clock_state.py` -> `browser_provider`.
Native node execution remains the default when `transport` is absent. Callable
is explicit opt-in, ignores repo/Python node parameters and does not spawn host
commands in the n8n process. Native legacy output/venv/display handling stays in
the existing branch. The fixture regression invokes that branch too.

Deployment-owned node env (not workflow input): `ORWELL_CALL_PORT` (1024–65535),
`ORWELL_CALL_TOKEN` (32–128 URL-safe characters). The endpoint is numeric IPv4
loopback only: no redirects, DNS, proxies or caller-selected target. The server
binds loopback only. A future production host-network exception or another
reviewed transport deployment is required for a container to reach the host;
none is configured here. No generic broker or production service manifest exists.

Request body, exact keys, version 1:

```json
{"version":1,"operation":"state","timeoutSeconds":30}
```

Authorization is `Bearer <deployment-token>`, compared constant-time server-side;
missing or duplicate Authorization fields are refused. JSON content type, fixed
route, maximum 256 request bytes, integer timeout 1–600 seconds; reject
unknown/duplicate keys, booleans/fractional timeouts, unsupported operations,
**any presence** of Transfer-Encoding (including empty/duplicate fields), and
missing/duplicate lengths. Before trusting the parsed header map or reading a
body, the server validates every raw header line: ASCII token field name,
immediate colon, printable ASCII value, CRLF ending and an explicit empty CRLF
terminator. Name whitespace, colonless lines, obs-fold, controls (including tabs),
non-ASCII and bare LF/CR are refused (400). Parser defects or an ignored remainder
also refuse. This deliberately narrower-than-general-HTTP contract prevents a
malformed suffix hiding Transfer-Encoding or duplicate mandatory fields; it does
not implement a general HTTP parser.

Callable clients must send exactly one `X-Orwell-Deadline-Ns` field: decimal
Linux `CLOCK_MONOTONIC` nanoseconds, stamped **before connect** as now +
(timeoutSeconds + 3) seconds. The compiled node uses `process.hrtime.bigint()`
and the server uses `time.monotonic_ns()`. Both must share the same kernel and
monotonic time namespace; remote hosts or offset time namespaces are unsupported.
This source-only candidate changes the unreleased callable protocol: older
callable clients without that field fail closed (400), never get a fresh
accept-time budget. Native/default transport is unchanged. The exact three-key
JSON body remains unchanged. Missing/duplicate/malformed/overlong deadlines
are 400; expired or insufficient admission budget is 504.

One serialized provider at a time, eight pending connections, two-second socket
inactivity timeout and three-second absolute request-parse deadline. A queued
socket is not admitted work: the serialized owner may send its refusal only
after earlier work ends, but the node stops waiting at its original deadline.
Queue, connect and parse time all consume the original three-second transport
allowance. Before spawning a provider, the server reserves its entire requested
timeout plus 100ms response margin inside the original caller deadline, rejecting
if that no longer fits. Provider runtime is also capped at that absolute deadline
minus the margin, never restarted after queueing. This preserves bounded
admission without a second worker/thread pool or platform-specific packet
timestamps. No automatic retries or concurrent provider calls are introduced.

Requests/headers are not logged. Slow response chunks do not extend the node's
absolute deadline. Provider stdout+stderr combined limit 64 KiB, nonblocking
reads, process-group kill/reap on timeout/failure/success, no shell. Timeout is
HTTP 504; failed provider is redacted HTTP 502. A timeout cannot undo an already
completed real external action, and an already-started action may have an
uncertain effect despite process termination. Re-read state under a reviewed
recovery policy before any future real retry; this is not cancellation or
exactly-once delivery.

Malformed framing/deadlines cannot execute a provider. Real production CLI
regressions occupy a slow inert state read, expire a short-deadline actual node
action, then fence the serialized queue with a successful state read and assert
no later provider launch/click. Raw empty/duplicate Transfer-Encoding variants
all refuse with zero provider events, as do the six malformed-line/hidden-field
review repros plus obs-fold, non-token names and control-byte cases. The no-egress
harness then exercises the actual node's allowed state/in/idempotent-in/out/state
path on the same production CLI. Parse deadlines, output ceilings,
process-group timeout and client response bounds also have regressions.

Response (200), `state` is populated for `state`, otherwise null:

```json
{"version":1,"operation":"state","success":true,"provider":"fixture","state":{"derived_status":"clocked_out","button_texts":["clock in","clock out"],"messages":[],"failures":[],"today_row":null}}
```

The sample is the schema illustration, not a captured portal result. Action
success is emitted only after the genuine action script's post-action checks.
Callable intentionally omits host paths/stdout/stderr/screenshots; workflows
requiring legacy diagnostic fields need owner review before opt-in. `state`
retains the genuine script's shape for existing status-based decisions.

Server startup is explicit CLI, no auto-start. Owner chooses high port, existing
private canonical state directory (mode 0700, separate from source and HOME,
non-link `outputs/`), provider and interpreter. The server uses its own Python
`sys.executable`, fixed adjacent scripts, fixed args, separate cwd and a fresh
allowlisted process environment. Native provider additionally requires
`--provider native --enable-native`; **not run or qualified here**. Native auth
continues to use the existing owner auth module/.env resolution; future
credential/browser/cache provisioning must be independently reviewed. No live
credentials, `.env`, vault responses or authenticated browsers were read/tested.

`ORWELL_BROWSER_PROVIDER` defaults to `native` for legacy direct scripts. Only
explicit `fixture` loads the inert Python page provider and bypasses auth and
Camoufox imports. A canonical absolute `ORWELL_FIXTURE_ROOT`, matching cwd,
`.orwell-fixture` marker with exact `disposable-orwell-fixture-v1\n`, disposable
`clock.json` and non-link output paths are required. Fixture screenshots produce
`.fixture.txt` event markers, **not real PNG screenshots**. Test-only
`tests/fixture_server.py` adds `/_fixture` for bounded state/delay setup; the owner
server never exposes it. Do not deploy the test subclass.

## Executable checks (isolated worktree only)

Use the already installed Node in PATH, an assigned private `TMPDIR`, and a
fresh private evidence output. Dependency bootstrap is `npm ci --ignore-scripts
--no-audit --no-fund` under a filtered environment; long jobs use `heavy`. No
package publish/release, browser fetch or build in deployed source.

```sh
npm run typecheck
npm run build
# No legacy auth imports in these unit tests; only inert page fixtures.
env -i HOME="$TMPDIR" PATH=/usr/bin:/bin TMPDIR="$TMPDIR" \
  /usr/bin/python3 -B -m unittest discover -s tests -v
# Node must be discoverable in the caller's filtered PATH for the local test.
python3 -B tests/run_callable_local.py
# Existing pinned Docker images ONLY: refuses absent images, never pulls.
env -i HOME="$TMPDIR" PATH=/usr/bin:/bin TMPDIR="$TMPDIR" \
  ORWELL_DOCKER_REHEARSAL=1 /usr/bin/python3 -B tests/rehearse_callable.py \
  --output "$HOME/.local/state/infra/n8n-3-upgrade/infr184/clockin/review-fresh"
```

Docker rehearsal copies only six Python files, generated candidate node bytes,
manifest/icon, inert auth/browser import tripwires and test harness. No checkout,
HOME, .n8n, .env, vault, display, Docker socket or timesheet mount. Pinned n8n
and Python containers share **one network-none namespace** (Python owns it,
n8n joins via `container:<exact-id>`); no host-network, no ports/mounts, matching
non-root UID/GID, dropped ALL capabilities, no-new-privileges, 1 CPU/512 MiB/
64 PIDs each, no restart. All command processes start through `env -i`.

Before start inspect/record both isolation configs and staged hashes. Harness
runs native n8n `PackageDirectoryLoader`, then the **actual compiled Orwell
node's execute method**, HTTP interface, fixed genuine state/action scripts and
fake browser/clock boundary. It verifies state/in/idempotent-in/out/state,
node/server refusals, auth/path/body limits, genuine unknown/error state guards
and hard provider timeout without a click. A separate production server CLI in
the same isolated Python container serves raw Transfer-Encoding regressions and
the actual-node queued-deadline regression; it is not monkey-patched/subclassed.
The test control server supplies inert state/delay/event observation only during
that regression. The queued action is observed after a successful read fences
the production server queue. The harness inspects loopback-only routes and
probes denied host bridge, host-native-n8n, LAN, tailnet, IPv4/IPv6 internet.
Cleanup removes only the two exact owned container IDs and verifies absence.
`receipt.json`, n8n stdout/stderr and independent provider event log persist.

## Limits / handoff gates

- This is a native package-loader + node-execute harness in the pinned image,
  **not** a full n8n workflow activation/task-runner/webhook test.
- Network-none proof is real; browser/clock data is explicitly fake. It does not
  qualify real login/MFA, display/cache/profile, portals, timesheets or an action.
- No real secrets or native provider provisioning proof. Local regression is
  secret-free but not network-isolated; no-egress acceptance comes from Docker.
- Callable wire output differs from legacy diagnostics by design. Parent must
  review all published consumers and explicitly migrate only accepted uses.
- Owner-local private roots protect against wire-selected paths, not a malicious
  local filesystem owner racing symlinks. Production deployment/auth transport,
  service supervision and replay/concurrency policy remain parent/owner gates.
- Independent review, reviewed owning-source landing/links and parent INFR-182
  evidence join remain required. No production install/restart/cutover authorized
  by a PASS fixture receipt; do not mark INFR-182 complete from this candidate.
