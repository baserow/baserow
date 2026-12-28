import threading
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from types import SimpleNamespace
from unittest import mock

import pytest
from celery.exceptions import SoftTimeLimitExceeded

from baserow.config.celery import _TaskRun
from baserow.contrib.database.rows.handler import RowHandler
from baserow.core.generative_ai.exceptions import GenerativeAIPromptError
from baserow.core.storage import get_default_storage
from baserow.core.task_limits import task_checkpoint
from baserow.core.user_files.handler import UserFileHandler
from baserow_premium.config.settings.settings import setup
from baserow_premium.fields.job_types import AIValueGenerator


@pytest.mark.parametrize(
    "configured,expected", [("0", 1), ("-1", 1), ("1", 1), ("3", 3), ("invalid", 5)]
)
def test_ai_generation_concurrency_setting(monkeypatch, configured, expected, mocker):
    monkeypatch.setenv("BASEROW_AI_FIELD_MAX_CONCURRENT_GENERATIONS", configured)
    warn = mocker.patch("baserow_premium.config.settings.settings.logger.warning")
    config = SimpleNamespace()
    setup(config)
    assert config.BASEROW_AI_FIELD_MAX_CONCURRENT_GENERATIONS == expected
    if configured in ("0", "-1"):
        assert "BASEROW_AI_FIELD_MAX_CONCURRENT_GENERATIONS" in warn.call_args.args[0]
    else:
        warn.assert_not_called()


@pytest.mark.django_db
def test_ai_parallel_execution(premium_data_fixture):
    storage = get_default_storage()

    user = premium_data_fixture.create_user()
    premium_data_fixture.create_premium_license_user(user=user)
    workspace = premium_data_fixture.create_workspace(user=user)
    database = premium_data_fixture.create_database_application(
        user=user, workspace=workspace
    )
    table = premium_data_fixture.create_database_table(database=database)
    file_field = premium_data_fixture.create_file_field(
        table=table, order=0, name="File"
    )
    ai_field = premium_data_fixture.create_ai_field(
        table=table, order=1, name="AI prompt", ai_file_field=file_field
    )
    user_file_1 = UserFileHandler().upload_user_file(
        user, "aifile.txt", BytesIO(b"Hello"), storage=storage
    )
    table_model = table.get_model()

    values = [
        {f"field_{file_field.id}": [{"name": user_file_1.name}]},
        {f"field_{file_field.id}": [{"name": user_file_1.name}]},
        {f"field_{file_field.id}": [{"name": user_file_1.name}]},
    ] * 10

    RowHandler().force_create_rows(
        user,
        table,
        values,
        model=table_model,
        send_realtime_update=False,
        send_webhook_events=False,
    )

    rows = table_model.objects.all()

    on_progress_mock = mock.Mock()

    gen = AIValueGenerator(user=user, ai_field=ai_field, on_progress=on_progress_mock)
    gen.process(rows.order_by("id"))

    assert len(rows) == 30
    assert gen.finished == len(rows)
    assert gen.error_msg is None
    assert on_progress_mock.called


@pytest.mark.django_db
def test_ai_parallel_execution_with_error(premium_data_fixture):
    storage = get_default_storage()
    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    premium_data_fixture.create_premium_license_user(user=user)

    workspace = premium_data_fixture.create_workspace(user=user)
    database = premium_data_fixture.create_database_application(
        user=user, workspace=workspace
    )
    table = premium_data_fixture.create_database_table(database=database)
    file_field = premium_data_fixture.create_file_field(
        table=table, order=0, name="File"
    )
    ai_field = premium_data_fixture.create_ai_field(
        table=table,
        order=1,
        name="AI prompt",
        ai_file_field=file_field,
        ai_generative_ai_type="test_generative_ai_prompt_error",
        ai_generative_ai_model="test_1",
    )
    user_file_1 = UserFileHandler().upload_user_file(
        user, "aifile.txt", BytesIO(b"Hello"), storage=storage
    )
    table_model = table.get_model()

    values = [
        {f"field_{file_field.id}": [{"name": user_file_1.name}]},
        {f"field_{file_field.id}": [{"name": user_file_1.name}]},
        {f"field_{file_field.id}": [{"name": user_file_1.name}]},
    ] * 10

    RowHandler().force_create_rows(
        user,
        table,
        values,
        model=table_model,
        send_realtime_update=False,
        send_webhook_events=False,
    )

    rows = table_model.objects.all()

    on_progress_mock = mock.Mock()
    gen = AIValueGenerator(
        user=user,
        ai_field=ai_field,
        on_progress=on_progress_mock,
    )

    with pytest.raises(GenerativeAIPromptError):
        gen.process(rows.order_by("id"))

    assert len(rows) == 30
    assert gen.finished == 5
    assert gen.error_msg is not None
    assert on_progress_mock.called


@pytest.mark.django_db
def test_concurrent_generations_share_one_thread_limit(premium_data_fixture):
    user = premium_data_fixture.create_user()
    ai_field = premium_data_fixture.create_ai_field(
        table=premium_data_fixture.create_database_table(user=user)
    )
    lock = threading.Lock()
    running = []
    peak = []

    def generate(field, row, *args, **kwargs):
        with lock:
            running.append(row)
            peak.append(len(running))
        time.sleep(0.02)
        with lock:
            running.remove(row)
        return "value"

    def process(generator, first_id):
        rows = [SimpleNamespace(id=first_id + i) for i in range(10)]
        generator.process(SimpleNamespace(iterator=lambda chunk_size: iter(rows)))

    generators = [AIValueGenerator(user, ai_field) for _ in range(3)]
    with (
        mock.patch(
            "baserow_premium.fields.job_types._generation_executor",
            ThreadPoolExecutor(2),
        ),
        mock.patch(
            "baserow_premium.fields.handler.AIFieldHandler.generate_value_with_ai",
            side_effect=generate,
        ),
        mock.patch(
            "baserow_premium.fields.handler.AIFieldHandler.resolve_prompt",
            return_value="prompt",
        ),
    ):
        threads = [
            threading.Thread(target=process, args=(generator, index * 100))
            for index, generator in enumerate(generators)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)

    assert [generator.finished for generator in generators] == [10, 10, 10]
    assert max(peak) == 2


@pytest.mark.django_db
def test_job_stops_polling_and_cancels_queued_rows_on_timeout(premium_data_fixture):
    user = premium_data_fixture.create_user()
    field = premium_data_fixture.create_ai_field(
        table=premium_data_fixture.create_database_table(user=user)
    )
    progress = mock.Mock()
    generator = AIValueGenerator(user, field, on_progress=progress)
    generator.max_concurrency = 2
    rows = SimpleNamespace(
        iterator=lambda chunk_size: iter([SimpleNamespace(id=1), SimpleNamespace(id=2)])
    )
    release = threading.Event()
    started = []

    def generate(field, row, *args, **kwargs):
        started.append((row.id, task_checkpoint()))
        release.wait(3)
        return "late"

    run = _TaskRun("ai")
    with (
        ThreadPoolExecutor(1) as executor,
        mock.patch("baserow_premium.fields.job_types._generation_executor", executor),
        mock.patch(
            "baserow_premium.fields.handler.AIFieldHandler.generate_value_with_ai",
            side_effect=generate,
        ),
        mock.patch(
            "baserow_premium.fields.handler.AIFieldHandler.resolve_prompt",
            return_value="prompt",
        ),
    ):
        run.set_time_limits(0.3, 5, None)
        try:
            with pytest.raises(SoftTimeLimitExceeded):
                run.call(generator.process, rows)
            assert generator.in_process[2].cancelled()
            assert len(started) == 1
            assert started[0][0] == 1
            assert started[0][1] <= time.monotonic()
        finally:
            release.set()
        assert executor.submit(task_checkpoint).result(timeout=3) is None
    progress.assert_not_called()


@pytest.mark.django_db
@pytest.mark.parametrize("seconds_left,level", [(60, "exception"), (-1, "info")])
def test_only_failures_before_the_deadline_are_logged_as_errors(
    premium_data_fixture, seconds_left, level
):
    user = premium_data_fixture.create_user()
    field = premium_data_fixture.create_ai_field(
        table=premium_data_fixture.create_database_table(user=user)
    )
    generator = AIValueGenerator(user, field)

    with (
        mock.patch("baserow_premium.fields.job_types.logger") as logger,
        mock.patch(
            "baserow_premium.fields.handler.AIFieldHandler.generate_value_with_ai",
            side_effect=TimeoutError("The provider did not answer."),
        ),
    ):
        generator.generate_value_for(
            SimpleNamespace(id=1), "prompt", time.monotonic() + seconds_left
        )

    assert [call[0] for call in logger.method_calls] == [level]
    assert isinstance(generator.results_queue.get_nowait().result, TimeoutError)
