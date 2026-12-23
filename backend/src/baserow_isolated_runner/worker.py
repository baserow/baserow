"""Run a trusted group's registered functions on a dedicated socket pair."""

import json
import socket
import sys
import time

from .functions import load_functions
from .protocol import CALL_TIMEOUT, execute, receive, send


def serve(functions):
    """Only the runner owns the other end. EOF also stops orphaned workers."""
    max_bytes = max(f.max_bytes for f in functions.values())
    with socket.socket(fileno=0) as conn:
        while True:
            conn.settimeout(None)
            if not conn.recv(1, socket.MSG_PEEK):
                return
            deadline = time.monotonic() + CALL_TIMEOUT
            request = receive(conn, deadline, max_bytes)
            function = functions[request["function"]]
            reply = execute(function, request["params"])
            send(conn, reply, deadline, function.max_bytes)


if __name__ == "__main__":
    serve(load_functions(json.loads(sys.argv[1])))
