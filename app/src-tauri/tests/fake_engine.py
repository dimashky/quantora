"""A stand-in for `python -m quantora_engine`, run by the system python3 in the Rust tests.

Usage: fake_engine.py <mode> [pidfile]

It reads the `init` line from stdin first (so the handshake is real), then behaves per mode:
  ready           READY, then handle control lines until `shutdown` or EOF (exit 0).
  never_ready        starts a grandchild, never prints READY.
  fail               prints a log line and an engine error JSON on stderr, exits 1.
  fail_child         starts a grandchild, then fails like `fail`.
  ignore_term        ignores SIGTERM and never reads stdin again; only SIGKILL stops it.
  ignore_term_child  `ignore_term` plus a grandchild that also ignores SIGTERM.
  spawn_child        starts a grandchild that outlives a clean exit on shutdown.
  crash_after:N      READY, then exits 3 after N seconds.
  locked_once:PATH   the first run (PATH missing) creates PATH and fails with store.locked;
                     later runs behave like `ready`.
  fail_final         fails like `fail`, with the final code store.migration_failed.
  capture:PATH       like `ready`, and appends every control line it receives (the init
                     line included, as parsed JSON) to PATH, for tests that check exactly
                     what the shell sent. Only tests with dummy secrets use it.

Every grandchild ignores SIGTERM. Modes that start one print `GRANDCHILD pid=N` on stderr
and, when a pidfile is given, write "<own pid> <grandchild pid>" to it.

Diagnostics go to stderr and never include the token or a secret value.
"""

import json
import os
import signal
import subprocess
import sys
import time

PORT = 43210


def read_init() -> dict:
    line = sys.stdin.readline()
    if not line:
        sys.exit(2)
    msg = json.loads(line)
    assert msg["type"] == "init", msg["type"]
    assert len(msg["token"]) >= 32
    print(f"INIT token_len={len(msg['token'])} secrets={sorted(msg['secrets'])}", file=sys.stderr, flush=True)
    return msg


def ready() -> None:
    print(f"READY port={PORT}", flush=True)


def capture(path: str | None, msg: dict) -> None:
    if path is not None:
        with open(path, "a") as f:
            f.write(json.dumps(msg) + "\n")


def serve_control(capture_to: str | None = None) -> None:
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        capture(capture_to, msg)
        if msg["type"] == "shutdown":
            print("SHUTDOWN", file=sys.stderr, flush=True)
            return
        if msg["type"] == "secret.update":
            state = "removed" if msg["value"] is None else "set"
            print(f"SECRET {msg['name']} {state}", file=sys.stderr, flush=True)
    print("EOF", file=sys.stderr, flush=True)


def spawn_grandchild() -> None:
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "while True: time.sleep(60)",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w") as f:
            f.write(f"{os.getpid()} {child.pid}")
    print(f"GRANDCHILD pid={child.pid}", file=sys.stderr, flush=True)


def fail(code: str = "store.locked") -> None:
    print("some log noise", file=sys.stderr, flush=True)
    err = {
        "code": code,
        "message": "The data folder is in use by another Quantora engine.",
        "hint": "Quit the other copy of Quantora.",
    }
    print(json.dumps(err), file=sys.stderr, flush=True)
    sys.exit(1)


def sleep_forever() -> None:
    while True:
        time.sleep(60)


def main() -> None:
    mode = sys.argv[1]
    if mode.startswith("ignore_term"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    init = read_init()

    if mode == "ready":
        ready()
        serve_control()
    elif mode == "secret_lines":
        ready()
        for line in (
            'SECRET {"set":{"chatgpt.refresh_token":"rt-1","evil.name":"x"}}',
            "not a secret line",
            'SECRET {"remove":["chatgpt.email"]}',
        ):
            sys.stdout.write(line + "\n")
            sys.stdout.flush()
        serve_control()
    elif mode == "never_ready":
        spawn_grandchild()
        sleep_forever()
    elif mode == "fail":
        fail()
    elif mode == "fail_child":
        spawn_grandchild()
        fail()
    elif mode == "ignore_term":
        ready()
        sleep_forever()
    elif mode == "ignore_term_child":
        spawn_grandchild()
        ready()
        sleep_forever()
    elif mode == "spawn_child":
        spawn_grandchild()
        ready()
        serve_control()
    elif mode == "fail_final":
        fail("store.migration_failed")
    elif mode.startswith("locked_once:"):
        marker = mode.split(":", 1)[1]
        if not os.path.exists(marker):
            open(marker, "w").close()
            fail()
        ready()
        serve_control()
    elif mode.startswith("capture:"):
        path = mode.split(":", 1)[1]
        capture(path, init)
        ready()
        serve_control(path)
    elif mode.startswith("crash_after:"):
        ready()
        time.sleep(float(mode.split(":", 1)[1]))
        sys.exit(3)
    else:
        print(f"unknown mode {mode}", file=sys.stderr, flush=True)
        sys.exit(2)


if __name__ == "__main__":
    main()
