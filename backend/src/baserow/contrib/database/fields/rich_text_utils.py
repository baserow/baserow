import itertools
import re
import string
from typing import Callable, Container, Iterator, Optional

from baserow.core.storage import get_default_storage
from baserow.core.user_files.handler import UserFileHandler

# Bounds the validation query, the URL resolution on every read and the files
# packed into an export for one cell.
MAX_RICH_TEXT_IMAGES = 100

# Embeddable even though the upload handler flags them ``is_image=False``: SVGs
# are active content when opened directly, but an ``<img>`` context never executes
# scripts or loads external resources. See the CSP headers on ``/media/``.
RENDERABLE_NON_IMAGE_EXTENSIONS = {"svg", "svgz"}

# Mirrored in richTextImageUtils.js, ASCII-only because ``\s`` and ``.`` differ in JS.
_WHITESPACE = r" \t\n\r\f\v"
# The backslash is excluded so escapes match unambiguously (no catastrophic backtracking).
_ALT_PATTERN = r"[^\[\]\\]*(?:\\[^\n][^\[\]\\]*)*"
# No path separators (storage traversal) and no ``)`` (it would end the URL early).
_NAME_PATTERN = rf"[a-zA-Z0-9]+_[a-zA-Z0-9]+\.[^\]{_WHITESPACE}/\\()]*"

# ``![alt][name]`` — the storage format of a Baserow user file image.
MARKDOWN_IMAGE_REGEX = re.compile(
    rf"!\[(?P<alt>{_ALT_PATTERN})\]\[(?P<name>{_NAME_PATTERN})\]"
)

# ``![alt][name](url)``, the API format; no ``(`` in the URL keeps failed matches linear.
MARKDOWN_IMAGE_WITH_URL_REGEX = re.compile(
    rf"(?P<ref>!\[(?P<alt>{_ALT_PATTERN})\]\[(?P<name>{_NAME_PATTERN})\])"
    rf"\((?P<url>[^(){_WHITESPACE}]*)\)"
)

_ESCAPED_BRACKET_REGEX = re.compile(r"\\([\[\]])")

# The editor reads a mention again after a token ending in ``_``, an escaped
# character or another mention, so only plain text before it keeps it literal.
_TEXT_BEFORE_MENTION = frozenset(string.ascii_letters + string.digits + ".%+-")
_ESCAPE_OR_MENTION = r"(?P<escape>\\.)|@[0-9]+(?![A-Za-z0-9])"
_MENTION_REGEX = re.compile(_ESCAPE_OR_MENTION)
# Readers show a link with an unsafe scheme as text, entities decoded.
_LINK_DESTINATION_CHAR = r"[^()<>\[\]\\|&\s\x00-\x20\x7f]"
_SAFE_SCHEME = r"(?!(?i:javascript|vbscript|file|data):)"
# Readers parse backslashes in titles differently and tables split cells at
# ``|``, so such titles and labels aren't kept.
_LINK_TITLE = r"""(?:"[^"\\|\n]*"|'[^'\\|\n]*'|\([^()\\|\n]*\))"""
_BRACKET_TEXT_CHAR = r"(?:[^\[\]\\|\n]|\\[^|\n])"
_MENTION_OR_LINK_REGEX = re.compile(
    r"(?P<definition_label>(?m:^)\[(?![\s\ufeff]*\])"
    rf"(?P<label>{_BRACKET_TEXT_CHAR}+)\]:)"
    rf"(?P<definition_target> *(?:\n[ \t]*)?{_SAFE_SCHEME}{_LINK_DESTINATION_CHAR}+)"
    rf"(?P<definition_title>(?: +| *\n[ \t]*){_LINK_TITLE})?"
    r"(?P<definition_end> *)(?=\n|\Z)"
    rf"|\[(?P<link_text>{_BRACKET_TEXT_CHAR}*)\]"
    rf"(?P<link_target>\([ \t]*{_SAFE_SCHEME}"
    rf"(?:{_LINK_DESTINATION_CHAR}"
    rf"|\({_LINK_DESTINATION_CHAR}*\))*)(?P<link_title>[ \t]+{_LINK_TITLE})?"
    rf"(?P<link_end>[ \t]*\))|{_ESCAPE_OR_MENTION}"
)
NEUTRAL_MENTION = "@user"
_LABEL_MENTION_REGEX = re.compile(r"@([0-9]+)(?![A-Za-z0-9])")
_BRACKETS_REGEX = re.compile(r"\\[\s\S]|\[(?:[^\[\]\\]|\\[\s\S])*\](?P<definition>:)?")
_REF_TOKEN_REGEX = re.compile(r"ref([0-9]+)")

# CommonMark 4.5: a fence is 3+ backticks or tildes indented by up to 3 spaces.
_FENCE_REGEX = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE_TAIL_REGEX = re.compile(r"[ \t]*\r?\n?")
_LINE_REGEX = re.compile(r"[^\n]*\n|[^\n]+\Z")
_BACKTICK_RUN_REGEX = re.compile(r"`+")
_BLANK_LINE_REGEX = re.compile(r"(\n[ \t]*\n)")


def _iter_fence_segments(content: str) -> Iterator[tuple[str, bool]]:
    """
    Splits ``content`` into fenced code blocks and the text around them. The
    fence lines belong to the code segment. An unclosed fence runs to the end.

    Lines end at ``\\n`` only, like the frontend: ``str.splitlines`` also breaks
    on ``\\r``, ``\\x1c`` or ``\\u2028``, and the two sides must agree on what
    is code.
    """

    text: list[str] = []
    code: list[str] = []
    fence_char = None
    fence_length = 0

    for line in _LINE_REGEX.findall(content):
        match = _FENCE_REGEX.match(line)
        if fence_char is None:
            if match:
                if text:
                    yield "".join(text), False
                    text = []
                fence_char = match.group(1)[0]
                fence_length = len(match.group(1))
                code.append(line)
            else:
                text.append(line)
        else:
            code.append(line)
            if (
                match
                and match.group(1)[0] == fence_char
                and len(match.group(1)) >= fence_length
                and _FENCE_CLOSE_TAIL_REGEX.fullmatch(line, match.end())
            ):
                yield "".join(code), True
                code = []
                fence_char = None

    if text:
        yield "".join(text), False
    if code:
        yield "".join(code), True


def _iter_inline_code_segments(content: str) -> Iterator[tuple[str, bool]]:
    """
    Splits ``content`` into inline code spans and the text around them. A run
    of ``n`` backticks opens a span that the next run of exactly ``n`` backticks
    closes (CommonMark 6.1). A backslash before a run escapes its first backtick,
    which then can't open a span. Runs are matched once each, so this is linear.
    """

    runs = [(m.start(), m.end()) for m in _BACKTICK_RUN_REGEX.finditer(content)]
    if not runs:
        yield content, False
        return

    by_length: dict[int, list[int]] = {}
    for index, (start, end) in enumerate(runs):
        by_length.setdefault(end - start, []).append(index)
    next_position: dict[int, int] = {}

    position = 0
    index = 0
    while index < len(runs):
        start, end = runs[index]
        backslash = start
        while backslash > position and content[backslash - 1] == "\\":
            backslash -= 1
        if (start - backslash) % 2:
            start += 1
        length = end - start
        if not length:
            index += 1
            continue
        candidates = by_length.get(length, [])
        cursor = next_position.get(length, 0)
        while cursor < len(candidates) and candidates[cursor] <= index:
            cursor += 1
        next_position[length] = cursor
        if cursor < len(candidates):
            closing = candidates[cursor]
            next_position[length] = cursor + 1
            if start > position:
                yield content[position:start], False
            yield content[start : runs[closing][1]], True
            position = runs[closing][1]
            index = closing + 1
        else:
            index += 1

    if position < len(content):
        yield content[position:], False


def iter_code_segments(content: str) -> Iterator[tuple[str, bool]]:
    """
    Yields ``(segment, is_code)`` pairs covering ``content`` in order. Code is a
    fenced block or an inline span, where markdown image syntax is literal text
    and must not be rewritten or resolved.
    """

    for segment, is_code in _iter_fence_segments(content):
        if is_code:
            yield segment, True
        else:
            for paragraph in _BLANK_LINE_REGEX.split(segment):
                if paragraph:
                    yield from _iter_inline_code_segments(paragraph)


def map_outside_code(content: str, transform: Callable[[str], str]) -> str:
    """
    Applies ``transform`` to every non-code segment of ``content`` and leaves
    code segments untouched.
    """

    return "".join(
        segment if is_code else transform(segment)
        for segment, is_code in iter_code_segments(content)
    )


def _text_segments(content: str) -> Iterator[str]:
    for segment, is_code in iter_code_segments(content):
        if not is_code:
            yield segment


def extract_user_file_names(content: Optional[str]) -> set[str]:
    """
    Extract UserFile names from markdown image syntax ``![alt][filename]``.

    :param content: Markdown text that may contain image references.
    :return: Set of UserFile name strings found in the content.
    """

    if not content:
        return set()

    return {
        match.group("name")
        for segment in _text_segments(content)
        for match in MARKDOWN_IMAGE_REGEX.finditer(segment)
    }


def count_image_references(content: Optional[str]) -> int:
    """
    Count image references in ``content``, including repeats of the same name.

    ``extract_user_file_names`` collapses duplicates, so it cannot bound how many
    ``<img>`` nodes a client renders for one cell.

    :param content: Markdown text that may contain image references.
    :return: The number of ``![alt][name]`` references in the content.
    """

    if not content:
        return 0

    return sum(
        1
        for segment in _text_segments(content)
        for _ in MARKDOWN_IMAGE_REGEX.finditer(segment)
    )


def resolve_user_file_urls(names: set[str]) -> dict[str, str]:
    """
    Resolve UserFile names to current storage URLs via pure path
    computation. No DB query — matches the FileField URL resolution
    pattern.

    :param names: Set of UserFile name strings to resolve.
    :return: Mapping of ``{user_file_name: url_string}``.
    """

    if not names:
        return {}

    handler = UserFileHandler()
    storage = get_default_storage()
    return {name: storage.url(handler.user_file_path(name)) for name in names}


def append_user_file_urls(content: Optional[str]) -> str:
    """
    Transform ``![alt][name]`` patterns into ``![alt][name](url)`` by
    appending resolved storage URLs inline.

    Already-resolved patterns ``![alt][name](url)`` are re-resolved
    with fresh URLs (handles signed URL expiry).

    :param content: Markdown text that may contain image references.
    :return: Content with resolved URLs appended to image references.
    """

    if not content:
        return content or ""

    # Cheap shortcut for the common case: no image syntax at all.
    if "![" not in content:
        return content

    content = strip_user_file_urls(content)

    names = extract_user_file_names(content)
    if not names:
        return content

    url_map = resolve_user_file_urls(names)

    def _replace(match):
        url = url_map.get(match.group("name"))
        if url:
            return f"{match.group(0)}({url})"
        return match.group(0)

    return map_outside_code(
        content, lambda segment: MARKDOWN_IMAGE_REGEX.sub(_replace, segment)
    )


def strip_user_file_urls(content: Optional[str]) -> str:
    """
    Strip resolved URLs from ``![alt][name](url)`` patterns, returning
    the DB-storage format ``![alt][name]``.

    :param content: Markdown text that may contain resolved image URLs.
    :return: Content with URLs stripped from image references.
    """

    if not content:
        return content or ""

    return map_outside_code(
        content,
        lambda segment: MARKDOWN_IMAGE_WITH_URL_REGEX.sub(r"\g<ref>", segment),
    )


def escape_user_file_references(
    content: Optional[str], names: Optional[Container[str]] = None
) -> Optional[str]:
    """
    Escapes ``![alt][name]`` references so they are stored and shown as literal text.

    :param content: Markdown text that may contain image references.
    :param names: Only escape the references to these names; all when omitted.
    :return: The content with those references escaped, or an empty value as is.
    """

    if not content:
        return content

    def _escape(match: re.Match) -> str:
        if names is not None and match.group("name") not in names:
            return match.group(0)
        # An escaped alt bracket would let an enclosing ``![`` match across it.
        return f"![{match.group('alt')}]\\[{match.group('name')}]"

    return map_outside_code(
        content, lambda segment: MARKDOWN_IMAGE_REGEX.sub(_escape, segment)
    )


def replace_user_file_images_with_alt(content: Optional[str]) -> str:
    """
    Replace all user file image references — ``![alt][name]`` and
    ``![alt][name](url)`` — with their alt text, producing a plain text
    representation of the content.

    :param content: Markdown text that may contain image references.
    :return: Content with image references replaced by their alt text.
    """

    if not content:
        return content or ""

    def _alt(match):
        return _ESCAPED_BRACKET_REGEX.sub(r"\1", match.group("alt"))

    def _replace(segment):
        segment = MARKDOWN_IMAGE_WITH_URL_REGEX.sub(_alt, segment)
        return MARKDOWN_IMAGE_REGEX.sub(_alt, segment)

    return map_outside_code(content, _replace)


def keep_first_image_references(content: Optional[str], limit: int) -> str:
    """
    Keep the first ``limit`` ``![alt][name]`` references and replace every later
    one with its alt text. Counts occurrences, not distinct names.

    :param content: Markdown text that may contain image references.
    :param limit: How many references to keep.
    :return: The content with the surplus references replaced by their alt text.
    """

    if not content:
        return content or ""

    kept = 0

    def _trim(match):
        nonlocal kept
        if kept < limit:
            kept += 1
            return match.group(0)
        return _ESCAPED_BRACKET_REGEX.sub(r"\1", match.group("alt"))

    return map_outside_code(
        content, lambda segment: MARKDOWN_IMAGE_REGEX.sub(_trim, segment)
    )


def _is_literal_mention(text: str, start: int) -> bool:
    before = start - 1
    if before < 0 or text[before] not in _TEXT_BEFORE_MENTION:
        return False
    backslashes = before
    while backslashes > 0 and text[backslashes - 1] == "\\":
        backslashes -= 1
    if (before - backslashes) % 2:
        return False
    digits = before
    while digits >= 0 and text[digits] in string.digits:
        digits -= 1
    return (digits < 0 or text[digits] != "@") and not _follows_email(text, start)


_EMAIL_LOCAL_CHARS = frozenset(string.ascii_letters + string.digits + "._+-")
_EMAIL_DOMAIN_CHARS = frozenset(string.ascii_letters + string.digits + "._-")
_EMAIL_DOMAIN_REGEX = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]*[A-Za-z0-9])+")


def _follows_email(text: str, start: int) -> bool:
    # The editor links an email address and reads a mention right after it.
    domain = start
    while domain > 0 and text[domain - 1] in _EMAIL_DOMAIN_CHARS:
        domain -= 1
    return (
        domain > 1
        and text[domain - 1] == "@"
        and text[domain - 2] in _EMAIL_LOCAL_CHARS
        and _EMAIL_DOMAIN_REGEX.fullmatch(text, domain, start) is not None
    )


def _starts_paragraph(text: str, line_start: int) -> bool:
    if line_start == 0:
        return True
    previous_line = text[text.rfind("\n", 0, line_start - 1) + 1 : line_start - 1]
    return not previous_line.strip(" \t")


def _map_mentions(
    text: str, transform: Callable[[re.Match], str], regex: re.Pattern
) -> str:
    definition_end = 0

    def _text(value: Optional[str]) -> str:
        return _map_mentions(value, transform, _MENTION_REGEX) if value else ""

    def _replace(match: re.Match) -> str:
        nonlocal definition_end
        groups = match.groupdict()
        if groups.get("definition_label") is not None:
            # A definition can't interrupt a paragraph.
            if len(groups["label"]) > 999 or (
                match.start() != definition_end
                and not _starts_paragraph(text, match.start())
            ):
                return _text(match.group())
            definition_end = match.end() + 1
            return (
                _text(groups["definition_label"])
                + groups["definition_target"]
                + _text(groups["definition_title"])
                + groups["definition_end"]
            )
        if groups.get("link_target") is not None:
            # A bare URL right before the link takes in its destination in the editor.
            if groups["link_title"] and (
                match.start() and text[match.start() - 1] not in string.whitespace
            ):
                return _text(match.group())
            link_text = _map_mentions(groups["link_text"], transform, regex)
            title = _text(groups["link_title"])
            return f"[{link_text}]{groups['link_target']}{title}{groups['link_end']}"
        if match.group("escape") or _is_literal_mention(text, match.start()):
            return match.group()
        return transform(match)

    return regex.sub(_replace, text)


def _map_all_mentions(content: str, transform: Callable[[re.Match], str]) -> str:
    # Code spans, autolinks and HTML can hide or break a link in one reader and
    # not the other, so link destinations only stay literal in plain text.
    plain = "`" not in content and "<" not in content
    regex = _MENTION_OR_LINK_REGEX if plain else _MENTION_REGEX
    return _map_mentions(content, transform, regex)


def neutralize_mentions(content: str) -> str:
    """
    Replaces every ``@<user id>`` in ``content`` that a reader could show as a
    mention with ``NEUTRAL_MENTION``, so that it points at no user. Code is
    rewritten too: no reader shows a mention there, but the backend can't tell
    code apart from text exactly like both readers. An ``@<digits>`` stays as
    written only where every reader keeps it as text: glued to a word that is not
    email-like, followed by a letter, escaped, or in a link destination in text
    without code or HTML.
    """

    if "@" not in content:
        return content

    return _map_all_mentions(
        _replace_mentions_in_brackets(content), lambda _: NEUTRAL_MENTION
    )


def _replace_mentions_in_brackets(content: str) -> str:
    """
    Gives every user id written in a link reference label its own ``ref<n>``
    token inside every pair of brackets, so that labels stay different once
    mentions are replaced and every link keeps its own destination, whatever
    the reader takes for a link or a definition.
    """

    label_ids = {
        user_id
        for match in _BRACKETS_REGEX.finditer(content)
        if match.group("definition")
        for user_id in _LABEL_MENTION_REGEX.findall(match.group())
    }
    if not label_ids:
        return content

    taken = {n.lstrip("0") for n in _REF_TOKEN_REGEX.findall(content.casefold())}
    free_tokens = (f"ref{n}" for n in itertools.count(1) if str(n) not in taken)
    tokens: dict[str, str] = {}

    def _token(match: re.Match) -> str:
        user_id = match.group(1)
        if user_id not in label_ids:
            return match.group()
        if user_id not in tokens:
            tokens[user_id] = next(free_tokens)
        return tokens[user_id]

    def _replace(match: re.Match) -> str:
        if match.group().startswith("\\"):
            return match.group()
        return _LABEL_MENTION_REGEX.sub(_token, match.group())

    return _BRACKETS_REGEX.sub(_replace, content)


def extract_mentioned_user_ids(content: str) -> set[int]:
    """
    Returns the user ids of every ``@<user id>`` in ``content`` that
    ``neutralize_mentions`` would replace.
    """

    user_ids: set[int] = set()

    def _collect(match: re.Match) -> str:
        if len(match.group()) <= 20:
            user_ids.add(int(match.group()[1:]))
        return match.group()

    if "@" in content:
        _map_all_mentions(content, _collect)
    return user_ids


def is_renderable_user_file(user_file) -> bool:
    """
    Whether the given user file may be embedded as an image in a rich text cell.

    :param user_file: A ``UserFile`` instance.
    :return: True if the file is an image or an SVG.
    """

    return bool(user_file.is_image) or (
        (user_file.original_extension or "").lower() in RENDERABLE_NON_IMAGE_EXTENSIONS
    )
