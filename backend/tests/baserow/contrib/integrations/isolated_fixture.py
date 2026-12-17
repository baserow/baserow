"""Independent offline adapter used only in runner tests."""

import os
import sys
import time

from baserow_isolated_runner.functions import IsolatedFunction


class InvalidValue(Exception):
    pass


class EchoFunction(IsolatedFunction):
    group = "fixture"
    type = "test.echo"
    exceptions = (InvalidValue,)
    safe_error_messages = ("Invalid test value",)
    inputs = {"value": str}
    outputs = {"value": str, "pid": int}

    def execute(self, value):
        """Simulate a malformed response, a process failure or a timeout."""
        if value == "declared":
            raise InvalidValue("Invalid test value")
        if value == "private":
            raise InvalidValue("private SDK token")
        if value == "unexpected":
            raise ValueError("private SDK token")
        if value == "crash":
            os._exit(1)
        if value == "hang":
            time.sleep(10)
        if value == "wrong":
            return {"value": 7, "pid": os.getpid()}
        return {"value": value, "pid": os.getpid()}


class InspectFunction(IsolatedFunction):
    group = "fixture"
    type = "test.inspect"
    outputs = {"pid": int, "loaded": list}

    def execute(self):
        return {
            "pid": os.getpid(),
            "loaded": sorted(
                {"django", "celery", "googleapiclient"}.intersection(sys.modules)
            ),
        }
