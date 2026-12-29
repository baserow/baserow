import time

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from baserow.core.generative_ai.http import AI_PROVIDER_TIMEOUT, get_upload_timeout
from baserow.core.generative_ai.registries import EmbedKindLimit, FileHandler
from baserow.core.task_limits import use_task_deadline
from baserow_premium.fields.ai_file import AIFile


def _make_ai_file(name: str, size: int, mime_type: str) -> AIFile:
    ai_file = AIFile(name=name, original_name=name, size=size, mime_type=mime_type)
    ai_file.read_content = lambda: b"content"  # type: ignore[assignment]
    return ai_file


class _ImageLimitedFileHandler(FileHandler):
    _EMBEDDABLE_EXTENSIONS = {".png", ".pdf"}
    _EMBED_KIND_LIMITS = (
        EmbedKindLimit(extensions=frozenset({".png"}), max_file_bytes=100, max_files=2),
    )


def test_embed_kind_limits_cap_file_size_and_count_per_kind():
    files = [
        _make_ai_file("a.png", 50, "image/png"),
        _make_ai_file("too-big.png", 101, "image/png"),
        _make_ai_file("b.png", 100, "image/png"),
        _make_ai_file("third.png", 50, "image/png"),
        _make_ai_file("unlimited.pdf", 500, "application/pdf"),
    ]

    prepared = _ImageLimitedFileHandler().prepare_files(files)

    assert [ai_file.name for ai_file in prepared] == ["a.png", "b.png", "unlimited.pdf"]


def test_file_handler_without_kind_limits_embeds_every_matching_file():
    class _UnlimitedFileHandler(FileHandler):
        _EMBEDDABLE_EXTENSIONS = {".png"}

    files = [_make_ai_file(f"{index}.png", 1000, "image/png") for index in range(3)]

    prepared = _UnlimitedFileHandler().prepare_files(files)

    assert len(prepared) == 3


class _UploadingFileHandler(FileHandler):
    _UPLOADABLE_EXTENSIONS = {".pdf"}

    def __init__(self, error):
        self.error = error
        self.uploads = 0

    def _upload(self, ai_file, workspace=None, settings_override=None):
        self.uploads += 1
        raise self.error


@pytest.mark.parametrize("error", [SoftTimeLimitExceeded(), TimeoutError()])
def test_no_file_is_uploaded_after_the_task_ran_out_of_time(error):
    deadline = time.monotonic() + 0.2

    class _Handler(_UploadingFileHandler):
        def _upload(self, *args, **kwargs):
            time.sleep(max(0, deadline - time.monotonic()))
            super()._upload(*args, **kwargs)

    handler = _Handler(error)
    files = [_make_ai_file(f"{i}.pdf", 1000, "application/pdf") for i in range(3)]

    with use_task_deadline(deadline), pytest.raises(type(error)):
        handler.prepare_files(files)

    assert handler.uploads == 1


def test_upload_attempts_share_the_time_left_in_the_task():
    assert get_upload_timeout(max_retries=2).read == AI_PROVIDER_TIMEOUT
    with use_task_deadline(time.monotonic() + 60):
        assert get_upload_timeout(max_retries=2).read == pytest.approx(20, abs=1)
