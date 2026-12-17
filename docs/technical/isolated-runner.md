# Isolated runner

Gmail Send Email and Enterprise Microsoft Teams prepare requests offline with
the official Google and Microsoft Graph clients. By default the SDKs run in
the calling process. A separate runner lets Django and Celery workers on one
host share a warm copy of each SDK. Enterprise JavaScript execution can use
the same supervisor or a dedicated one. It always starts a fresh Wasmtime
process, including in inline mode.

## Select the execution mode

Set `BASEROW_ISOLATED_RUNNER_MODE` for Django and Celery, then restart them.
An explicit mode takes precedence over the socket path. With no mode configured,
a socket path selects `socket` and an empty path selects `inline`.

- `inline` runs the registered SDK function inside the calling process. This is
  the default for the all-in-one image. No supervisor or socket is required.
  Each process loads and retains the SDK on first use. JSON limits and contract
  checks still apply. The caller provides the execution deadline. There is no
  separate process to terminate on a timeout or crash.
- `socket` requires `BASEROW_ISOLATED_RUNNER_SOCKET` and uses the supervisor
  described below. A failed call never switches to inline execution.

## Start and stop the socket runner

Install the backend dependencies from the lock file. Run the supervisor in the
foreground under the same Unix user as Baserow. For example, from the repository
root with the development environment installed, run

```bash
install -d -m 700 "$HOME/.baserow-isolated-runner"
just b run python -m baserow_isolated_runner.server "$HOME/.baserow-isolated-runner/runner.sock" --idle 60
```

Set `BASEROW_ISOLATED_RUNNER_SOCKET` to that absolute socket path in both the web
and Celery environments and restart those processes. Keep the path short enough
for Unix sockets. Use a separate directory for each installation. The existing
feature flags, licenses, OAuth apps, account selection and permissions still apply.

At startup a temporary Python process loads the isolated function registry and emits
a manifest of function names, modules and classes. It generates an ephemeral
signing key and exits before the supervisor starts listening. Allow memory for
Django during startup. The supervisor and worker processes import only lightweight
adapter modules. Django configuration initializes Celery when needed, including
the existing `celery -A baserow` command.

Use the same installed integrations and plugins in the runner and callers.
For Teams, include both Premium and Enterprise source roots on `PYTHONPATH`.
The development command above sets them. OSS-only installations register Gmail
and omit Teams and JavaScript execution.
Discovery uses the base settings and inherits absolute Python source paths,
`BASEROW_OSS_ONLY`, `BASEROW_PLUGIN_DIR`, `FEATURE_FLAGS` and
`BASEROW_ENTERPRISE_CODE_RUNNER_DEFAULT_TYPE`. Restart the
supervisor after changing function registrations.

For single-host Docker Compose, use backend images built from the same revision
with the runner installed. Pre-create an empty host directory owned by the
container user (default UID 9999) with mode 0700. Set
`BASEROW_ISOLATED_RUNNER_DIR` to its absolute host path. The optional overlay sets
the socket path for the backend and main Celery worker, mounts the directory
read-only in those clients and runs the supervisor without network access.

```bash
docker compose -f docker-compose.yml -f docker-compose.isolated-runner.yml up -d
```

Mount the same directory and set the socket path for any additional dispatch
workers. Separate hosts need their own supervisors. Network filesystems and
remote calls are unsupported. To stop using the shared runner, set the mode to
`inline`, unset the optional ephemeral socket and restart callers before stopping the supervisor. Send SIGTERM or
SIGINT to drain current calls, reap children and unlink the socket. A lock
prevents two supervisors from claiming the same socket after a crash.

## Enterprise JavaScript execution

The default supervisor accepts both persistent SDK calls and ephemeral
commands. The Enterprise code service sends the code and JSON context to the
registered `code.wasmtime_quickjs` function. The supervisor starts Wasmtime
directly with the fixed QuickJS wrapper. Only stdin carries user data. The
guest receives no directory, environment or network grants. Each invocation
gets a new process. The service validates the result before returning it.

To give each workload its own capacity, start two supervisors in separate
private directories. Run each command under a process manager.

```bash
install -d -m 700 "$HOME/.baserow-sdk" "$HOME/.baserow-code"
just b run python -m baserow_isolated_runner.server "$HOME/.baserow-sdk/run.sock" --workers persistent
just b run python -m baserow_isolated_runner.server "$HOME/.baserow-code/run.sock" --workers ephemeral
```

Set `BASEROW_ISOLATED_RUNNER_SOCKET` to the SDK socket and
`BASEROW_ISOLATED_RUNNER_EPHEMERAL_SOCKET` to the code socket on Django and
Celery. Use absolute paths. The latter takes precedence for ephemeral calls
even with inline SDKs. Leave it unset to follow the shared mode and socket.
A missing socket fails the call without retrying locally. For container
deployments, mount only the corresponding directory in each supervisor,
run without network access and apply container CPU and memory limits.

Install Wasmtime and qjs.wasm wherever the command runs. In socket mode the
caller needs neither executable nor module. Configure the following on the
supervisor, or on Django and Celery for inline execution.

| Variable | Default |
| --- | --- |
| `BASEROW_ENTERPRISE_CODE_RUNNER_WASMTIME_EXECUTABLE` | `wasmtime` on PATH |
| `BASEROW_ENTERPRISE_CODE_RUNNER_QUICKJS_WASM_PATH` | `/usr/local/lib/baserow/qjs.wasm` |
| `BASEROW_ENTERPRISE_CODE_RUNNER_TIMEOUT_SECONDS` | 5 |
| `BASEROW_ENTERPRISE_CODE_RUNNER_MEMORY_LIMIT_BYTES` | 16777216 |
| `BASEROW_ENTERPRISE_CODE_RUNNER_FUEL_LIMIT` | 1000000000 |

Keep the timeout and `BASEROW_ENTERPRISE_CODE_RUNNER_DEFAULT_TYPE` consistent
between callers and supervisors. An empty default type disables registration.
The socket deadline includes two extra seconds for transport and cleanup.
Each stdout and stderr stream is limited to 1 MiB. The code socket allows
3 MiB per JSON frame including escaping and metadata. No script, context,
or output is included in supervisor logs.

## Operation and monitoring

The synchronous client connects directly, including inside Celery tasks.
One asyncio event loop in the supervisor handles Unix sockets, subprocess
lifecycle and deadlines. SDK functions run synchronously in their own group
process. An idle timer or child exit triggers cleanup without polling.
Each request and response is one JSON object with a four-byte big-endian
length and a limit of 64 KiB for SDK calls. Only registered names and exact parameter keys
and types are accepted. Each persistent group handles one call at a time. Up to four
worker processes and 16 active or waiting client handlers share a supervisor.
Persistent workers retain their slots while idle. Concurrent ephemeral commands
use the remaining slots until they exit. The listener backlog is 16.
SDK calls have a five-second deadline including queue
time and cold start. Excess requests fail. An interrupted or malformed worker exchange discards
the child and a subsequent call can start a new one. Idle children exit after
60 seconds by default. Use `--idle` to change this in seconds.

Monitor supervisor logs for child starts and stops, PIDs, failures and capacity
warnings. Watch child RSS, cold start frequency and dispatch latency. The
Compose health check only checks for the socket. To exercise discovery without
sending a message, run this from a configured backend environment

```bash
python -c 'import os; from baserow_isolated_runner.protocol import call; call(os.environ["BASEROW_ISOLATED_RUNNER_SOCKET"], "gmail.prepare_send", {})'
```

This check warms the child and resets its idle timer.

## Trust and delivery

The private directory, socket (0600), installed adapters and processes sharing
the service UID are trusted. Process separation manages memory. It does not
sandbox malicious code. Use trusted parent directories and restrict network
access at deployment. The persistent child only inherits a socket, discarded output streams
and a Python source path. No executable name comes from a client.

Gmail accepts an empty object. Only a fixed placeholder reaches the SDK, which
uses bundled discovery with no HTTP transport. Baserow checks the full method,
URL, headers and body template before inserting the MIME message or obtaining
a token. The existing OAuth transport applies outbound policy, response limits,
deadlines and one refresh after an explicit 401. Preparation failures stop
before delivery. A lost send response never triggers an automatic resend or
fallback here. A manual rerun or externally redelivered job can still send a
second message. Check the sending account before repeating an ambiguous action.

### Microsoft Teams

The Enterprise app registers `teams.prepare_send` for channel and chat posts
and `teams.prepare_picker` for listing joined teams, channels and chats. They
share the `microsoft` group. The adapter receives only a destination kind or a
resource name. It uses Graph's generated request builders and a JSON serializer
without any HTTP transport. IDs, message text and tokens stay in Baserow.

Baserow checks the returned method, template URL and message body or query
parameters. Only the configured Graph host receives requests, including when
using a national cloud. Baserow quotes IDs as individual path segments, escapes
the message, attaches OAuth credentials and handles delivery. Picker cache hits
skip preparation. Subsequent pages use validated Graph continuation links.

## Register an isolated function

Define a top-level `IsolatedFunction` subclass in the integration's
`isolated_functions.py`. Give it a process group (`group`), a unique wire name (`type`), and
`inputs` and `outputs` mapping field names to JSON-compatible Python types.
Inputs default to an empty object. Implement `execute(self, **params)` with
the named arguments declared by the function. Import SDK dependencies inside
the function and cache only account-independent state. Keep the module and
its parent packages runnable without Django or Celery.

Register an instance once in the app's `ready()` method. For example, the
integrations app registers Gmail request preparation as follows.

```python
from baserow.contrib.integrations.google.isolated_functions import GmailPrepareSend
from baserow.core.isolated_functions.registries import isolated_function_registry

isolated_function_registry.register(GmailPrepareSend())
```

Call `GmailPrepareSend.run()` from any backend caller. Pass named inputs to
`run()` for functions that declare them. The registry rejects duplicate names
and only the registered class can run. Both execution modes create a fresh
instance per call. Callers remain responsible for permissions and validating
nested values and destinations before attaching credentials.

Persistent functions with the same `group` share one child in socket mode, even across
apps and modules. A new function only needs an adapter and registration.
See `backend/tests/baserow/contrib/integrations/isolated_fixture.py` for another
adapter and `test_isolated_runner.py` for the sharing and isolation tests.

## Adapter exceptions

A Python exception raised by an adapter produces a JSON error reply. A
persistent worker can serve the next request after a valid error reply.
A crash, malformed reply or execution timeout still discards that worker.
Transport failures raise `RunnerError` without retrying the call.

An adapter can declare exception classes and exact public messages. Use
lightweight application exceptions that accept one message argument.

```python
class InvalidDestination(Exception):
    pass


class PrepareRequest(IsolatedFunction):
    # Other function attributes omitted.
    exceptions = (InvalidDestination,)
    safe_error_messages = ("Unsupported destination",)
```

In both modes, callers can catch `InvalidDestination` directly. Only the exact
module and qualified class name of a locally declared exception can match.
The client never imports a module named in a reply. Only an exact match
against a single string argument permits a public message. Other messages
become `Isolated function failed`.

Unexpected errors and unsupported exception constructors raise
`RemoteExecutionError`, a subclass of `RunnerError`. Its `diagnostic` contains
the exception type, module, filtered message and up to 12 frames with file
basenames, function names and line numbers. The registry logs these diagnostics
as `isolated_error` before the service maps the failure to its user-facing
message. Do not include arguments, source lines, locals or credentials in
diagnostics. Wasmtime guest errors retain their existing code service handling.

## Local Gmail measurements

Measured with CPython 3.14.4 and google-api-python-client 2.204.1 on Linux.
Time `prepare_gmail_send("SGVsbG8=")` in a fresh Django process for each mode.
Measure the first call and the median of 100 subsequent calls with a monotonic
clock. Sample RSS with psutil before the first call and after warmup. This
excludes supervisor startup, MIME generation, OAuth and network I/O.

| Mode | First call | Warm median | Caller RSS increase | Additional processes (RSS) |
| --- | ---: | ---: | ---: | --- |
| Inline | 470 ms | 0.024 ms | 9.6 MiB | None |
| Socket | 425 ms | 0.217 ms | <0.1 MiB | Supervisor 23.1 MiB, Gmail 46.4 MiB |

RSS includes shared pages. These numbers describe one local run and do not
estimate production throughput.


## Local Teams measurements

With CPython 3.14.4 and msgraph-sdk 1.68.0 on Linux, a synthetic
`TeamsPrepareSend.run(destination="channel")` took 136 ms on the first socket
call and a median of 0.211 ms over 100 warm calls. The Microsoft child used
44.7 MiB RSS after warmup and 45.0 MiB after also preparing a chat post and
all three pickers. Inline preparation took 30 ms on first use and a median
of 0.103 ms for 100 warm calls, adding 6.0 MiB RSS to the Django process.
These timings exclude supervisor startup and network I/O.
