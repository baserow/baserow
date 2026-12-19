"""Gmail's static discovery request template. No credentials or message data."""

import json
from functools import cache

from baserow_isolated_runner.functions import IsolatedFunction


@cache
def messages():
    from googleapiclient.discovery import build

    # No HTTP transport, no automatic credentials and no remote discovery.
    return (
        build(
            "gmail", "v1", http=object(), static_discovery=True, cache_discovery=False
        )
        .users()
        .messages()
    )


class GmailPrepareSend(IsolatedFunction):
    group = "google"
    type = "gmail.prepare_send"
    outputs = {"method": str, "url": str, "headers": dict, "body": dict}

    def execute(self):
        """Only return the application headers. Drop SDK transport metadata."""
        request = messages().send(userId="me", body={"raw": "PLACEHOLDER"})
        return {
            "method": request.method,
            "url": request.uri,
            "headers": {
                name: value
                for name, value in request.headers.items()
                if name not in ("accept-encoding", "user-agent", "x-goog-api-client")
            },
            "body": json.loads(request.body),
        }
