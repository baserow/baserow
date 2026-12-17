"""Google Docs v1 plain-text projection and literal editing requests."""

import json
import re
from uuid import uuid4

from baserow.core.formula.validator import ensure_string
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteRefusedDispatchException,
)

MAX_TEXT = 100_000
MAX_TABS = 100
ID = re.compile(r"[a-zA-Z0-9_-]{1,256}")
DOC_URL = re.compile(
    r"https://docs\.google\.com/document/(?:u/\d+/)?d/([\w-]+)(?:[/?#].*)?"
)


def document_id(value):
    match = DOC_URL.fullmatch(value.strip())
    identifier = match[1] if match else value.strip()
    if not ID.fullmatch(identifier):
        raise InvalidContextContentDispatchException(
            "Enter a Google document ID or URL."
        )
    return identifier


def document_info(identifier, title):
    if (
        not isinstance(identifier, str)
        or not ID.fullmatch(identifier)
        or not isinstance(title, str)
    ):
        raise RemoteRefusedDispatchException(
            "Google returned invalid document metadata."
        )
    return {
        "document_id": identifier,
        "file_id": identifier,
        "title": title,
        "url": f"https://docs.google.com/document/d/{identifier}/edit",
    }


def body_text(content):
    """Read body paragraphs, including nested tables and tables of contents."""
    for block in content:
        for element in block.get("paragraph", {}).get("elements", []):
            yield element.get("textRun", {}).get("content", "")
        for row in block.get("table", {}).get("tableRows", []):
            for cell in row.get("tableCells", []):
                yield from body_text(cell.get("content", []))
        if "tableOfContents" in block:
            yield from body_text(block["tableOfContents"].get("content", []))


def project_document(data):
    """Flatten tabs in UI order with one character budget across all bodies."""
    result = document_info(data.get("documentId"), data.get("title"))
    tabs = []
    remaining = MAX_TEXT
    truncated = False
    try:
        pending = list(reversed(data["tabs"]))
        while pending and len(tabs) < MAX_TABS:
            tab = pending.pop()
            pending.extend(reversed(tab.get("childTabs", [])))
            content = tab["documentTab"]["body"].get("content", [])
            text = "".join(body_text(content))
            truncated |= len(text) > remaining
            tabs.append(
                {
                    "tab_id": tab["tabId"],
                    "title": tab["title"],
                    "text": text[:remaining],
                }
            )
            remaining = max(0, remaining - len(text))
        if not tabs:
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise RemoteRefusedDispatchException(
            "Google returned invalid document tabs."
        ) from None
    return {
        **result,
        "tabs": tabs,
        "text": "".join(tab["text"] for tab in tabs),
        "truncated": truncated or bool(pending),
    }


def replace_request(search, replacement, tab_id=""):
    return {
        "replaceAllText": {
            "containsText": {"text": search, "matchCase": True},
            "replaceText": replacement,
            **({"tabsCriteria": {"tabIds": [tab_id]}} if tab_id else {}),
        }
    }


def template_requests(variables):
    """Validate before copying. Temporary tokens prevent cascading replacements."""
    if variables is None:
        return []
    if isinstance(variables, str) and len(variables) <= MAX_TEXT:
        try:
            variables = json.loads(variables or "{}")
        except (ValueError, RecursionError):
            raise InvalidContextContentDispatchException(
                "Enter variables as a JSON object."
            ) from None
    if not isinstance(variables, dict) or len(variables) > 100:
        raise InvalidContextContentDispatchException(
            "Provide an object of up to 100 variables."
        )
    masks, values = [], []
    remaining = MAX_TEXT
    for name, value in variables.items():
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[^{}\r\n]{1,128}", name)
            or not name.strip()
        ):
            raise InvalidContextContentDispatchException(
                "Enter variable names without braces."
            )
        if isinstance(value, (dict, list)):
            raise InvalidContextContentDispatchException(
                "Variable values must be scalar."
            )
        text = ensure_string(value)
        remaining -= len(text)
        if remaining < 0:
            raise InvalidContextContentDispatchException(
                "Template values exceed 100,000 characters."
            )
        token = uuid4().hex
        masks.append(replace_request("{{" + name + "}}", token))
        values.append(replace_request(token, text))
    return masks + values
