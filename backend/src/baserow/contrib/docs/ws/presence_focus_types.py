import re

from baserow.ws.registries import MAX_ID, PresenceFocusType

# A Yjs relative position encoded with `Y.encodeRelativePosition` and base64. It
# holds a few variable length integers and at most a short type name, so real
# ones are far below this limit.
RELATIVE_POSITION_PATTERN = re.compile(r"^[A-Za-z0-9+/]{1,256}={0,2}$")


def _validate_relative_position(value: object) -> str:
    if not isinstance(value, str) or not RELATIVE_POSITION_PATTERN.match(value):
        raise ValueError("Not an encoded relative position")
    return value


class DocsPageFocusType(PresenceFocusType):
    """
    The docs page someone has open, with their selection in it as Yjs relative
    positions, so it stays on the same text while others edit before it. The
    selection is null while the page has no text selection, like when the title
    is focused.
    """

    type = "docs_page"

    def validate(self, raw_focus: dict) -> dict:
        page_id = raw_focus.get("page_id")
        if (
            not isinstance(page_id, int)
            or isinstance(page_id, bool)
            or not 0 < page_id <= MAX_ID
        ):
            raise ValueError("page_id must be an id")

        anchor = raw_focus.get("anchor")
        head = raw_focus.get("head")
        if anchor is None and head is None:
            return {"type": self.type, "page_id": page_id, "anchor": None, "head": None}

        return {
            "type": self.type,
            "page_id": page_id,
            "anchor": _validate_relative_position(anchor),
            "head": _validate_relative_position(head),
        }
