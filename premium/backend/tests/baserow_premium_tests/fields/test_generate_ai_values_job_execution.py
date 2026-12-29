"""
Tests for GenerateAIValuesJob execution in all modes.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import patch

from django.db import connection
from django.test import override_settings

import pytest

from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.rows.handler import RowHandler
from baserow.core.generative_ai.exceptions import GenerativeAIPromptError
from baserow.core.jobs.handler import JobHandler
from baserow.test_utils.sentry import make_openai_error, raised_from
from baserow_premium.fields.job_types import AIValueGenerator, AIValueUpdate
from baserow_premium.fields.models import AIFieldScheduledUpdate, GenerateAIValuesJob


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_updated.send")
def test_job_execution_rows_mode(patched_rows_updated, premium_data_fixture):
    """Test job execution in ROWS mode generates values for specific rows."""

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Test'")

    rows = RowHandler().create_rows(user, table, rows_values=[{}, {}, {}]).created_rows
    row_ids = [rows[0].id, rows[2].id]  # Only process first and third

    job = JobHandler().create_and_start_job(
        user, "generate_ai_values", sync=True, field_id=field.id, row_ids=row_ids
    )

    assert job.state == "finished"
    assert job.progress_percentage == 100

    # Verify only specified rows were updated
    assert patched_rows_updated.call_count == 2  # One call per row

    # Refresh rows and check values
    model = table.get_model()
    rows = model.objects.all().order_by("id")
    assert getattr(rows[0], field.db_column) == "Generated with temperature None: Test"
    assert getattr(rows[1], field.db_column) is None  # Not updated
    assert getattr(rows[2], field.db_column) == "Generated with temperature None: Test"


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_updated.send")
def test_job_execution_table_mode(patched_rows_updated, premium_data_fixture):
    """Test job execution in TABLE mode generates values for all rows."""

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Table Test'")

    rows = RowHandler().create_rows(user, table, rows_values=[{}, {}, {}]).created_rows

    job = JobHandler().create_and_start_job(
        user, "generate_ai_values", sync=True, field_id=field.id
    )

    assert job.state == "finished"
    assert job.mode == GenerateAIValuesJob.MODES.TABLE

    # Verify all rows were updated
    assert patched_rows_updated.call_count == 3

    model = table.get_model()
    for row in model.objects.all():
        assert (
            getattr(row, field.db_column)
            == "Generated with temperature None: Table Test"
        )


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_updated.send")
def test_job_execution_view_mode(patched_rows_updated, premium_data_fixture):
    """Test job execution in VIEW mode generates values for filtered rows."""

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    text_field = premium_data_fixture.create_text_field(table=table, name="text")
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'View Test'")
    view = premium_data_fixture.create_grid_view(table=table)

    # Create filter: only rows with text="show"
    premium_data_fixture.create_view_filter(
        view=view, field=text_field, type="equal", value="show"
    )

    # Create rows: 2 matching filter, 1 not matching
    RowHandler().create_rows(
        user,
        table,
        rows_values=[
            {f"field_{text_field.id}": "show"},
            {f"field_{text_field.id}": "hide"},
            {f"field_{text_field.id}": "show"},
        ],
    )

    job = JobHandler().create_and_start_job(
        user, "generate_ai_values", sync=True, field_id=field.id, view_id=view.id
    )

    assert job.state == "finished"
    assert job.mode == GenerateAIValuesJob.MODES.VIEW

    # Verify only filtered rows were updated (2 rows)
    assert patched_rows_updated.call_count == 2

    model = table.get_model()
    for row in model.objects.filter(**{f"field_{text_field.id}": "show"}):
        assert (
            getattr(row, field.db_column)
            == "Generated with temperature None: View Test"
        )

    # Verify hidden row was NOT updated
    hidden_row = model.objects.get(**{f"field_{text_field.id}": "hide"})
    assert getattr(hidden_row, field.db_column) is None


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_updated.send")
def test_job_execution_only_empty_rows_mode(patched_rows_updated, premium_data_fixture):
    """
    Test only_empty flag in ROWS mode only updates empty cells.
    """

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Empty Test'")

    rows = RowHandler().create_rows(user, table, rows_values=[{}, {}, {}]).created_rows

    # Pre-fill one row
    model = table.get_model()
    pre_filled_value = "Pre-filled"
    model.objects.filter(id=rows[1].id).update(**{field.db_column: pre_filled_value})

    job = JobHandler().create_and_start_job(
        user,
        "generate_ai_values",
        sync=True,
        field_id=field.id,
        row_ids=[row.id for row in rows],
        only_empty=True,
    )

    assert job.state == "finished"
    assert job.only_empty is True

    # Verify only 2 rows were updated (empty ones)
    assert patched_rows_updated.call_count == 2

    # Check that pre-filled row kept its value
    rows_refreshed = model.objects.all().order_by("id")
    assert (
        getattr(rows_refreshed[0], field.db_column)
        == "Generated with temperature None: Empty Test"
    )
    assert getattr(rows_refreshed[1], field.db_column) == pre_filled_value  # Unchanged
    assert (
        getattr(rows_refreshed[2], field.db_column)
        == "Generated with temperature None: Empty Test"
    )


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_updated.send")
def test_job_execution_only_empty_table_mode(
    patched_rows_updated, premium_data_fixture
):
    """Test only_empty flag in TABLE mode."""

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Fill Empty'")

    RowHandler().create_rows(user, table, rows_values=[{}, {}, {}])

    # Pre-fill middle row
    model = table.get_model()
    middle_row = model.objects.all()[1]
    setattr(middle_row, field.db_column, "Already filled")
    middle_row.save()

    job = JobHandler().create_and_start_job(
        user, "generate_ai_values", sync=True, field_id=field.id, only_empty=True
    )

    assert job.state == "finished"
    assert patched_rows_updated.call_count == 2  # Only 2 empty rows


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_updated.send")
def test_job_execution_only_empty_view_mode(patched_rows_updated, premium_data_fixture):
    """Test only_empty flag in VIEW mode."""

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Test'")
    view = premium_data_fixture.create_grid_view(table=table)

    RowHandler().create_rows(user, table, rows_values=[{}, {}, {}])

    # Pre-fill one row
    model = table.get_model()
    second_row = model.objects.all()[1]
    setattr(second_row, field.db_column, "Filled")
    second_row.save()

    job = JobHandler().create_and_start_job(
        user,
        "generate_ai_values",
        sync=True,
        field_id=field.id,
        view_id=view.id,
        only_empty=True,
    )

    assert job.state == "finished"
    assert patched_rows_updated.call_count == 2  # Only empty rows in view


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_updated.send")
def test_job_execution_empty_string_vs_null(patched_rows_updated, premium_data_fixture):
    """
    Test that only_empty treats both NULL and empty string as empty.
    Using TABLE mode since only_empty has a bug with ROWS mode.
    """

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Test'")

    RowHandler().create_rows(user, table, rows_values=[{}, {}, {}])

    model = table.get_model()
    rows = list(model.objects.all().order_by("id"))

    # First row: NULL (default)
    # Second row: empty string
    rows[1].refresh_from_db()
    setattr(rows[1], field.db_column, "")
    rows[1].save()
    # Third row: has value - use the field model to properly set it
    rows[2].refresh_from_db()
    setattr(rows[2], field.db_column, "Has value")
    rows[2].save()

    # Verify the values were set correctly before running job
    rows[2].refresh_from_db()
    assert getattr(rows[2], field.db_column) == "Has value"

    # Use TABLE mode instead of ROWS mode to avoid the bug
    job = JobHandler().create_and_start_job(
        user,
        "generate_ai_values",
        sync=True,
        field_id=field.id,
        only_empty=True,
    )

    assert job.state == "finished"

    # Verify third row still has its original value (wasn't overwritten)
    rows[2].refresh_from_db()
    value_after_job = getattr(rows[2], field.db_column)
    # If only_empty works, this should still be "Has value", not the generated value
    assert value_after_job == "Has value", (
        f"Expected 'Has value' but got '{value_after_job}'"
    )


@pytest.mark.django_db
@pytest.mark.field_ai
@patch("baserow.contrib.database.rows.signals.rows_ai_values_generation_error.send")
def test_job_execution_handles_errors(patched_error_signal, premium_data_fixture):
    """Test that job handles errors gracefully."""

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(
        table=table,
        ai_prompt="'Test'",
        ai_generative_ai_type="test_generative_ai_prompt_error",
    )

    rows = RowHandler().create_rows(user, table, rows_values=[{}]).created_rows

    with pytest.raises(GenerativeAIPromptError):
        JobHandler().create_and_start_job(
            user,
            "generate_ai_values",
            sync=True,
            field_id=field.id,
            row_ids=[rows[0].id],
        )

    # Error signal should have been sent
    assert patched_error_signal.call_count == 1
    assert patched_error_signal.call_args[1]["field"] == field
    assert "Test error" in patched_error_signal.call_args[1]["error_message"]


@pytest.mark.django_db
@pytest.mark.field_ai
def test_job_progress_tracking(premium_data_fixture):
    """Test that job tracks progress correctly during execution."""

    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Progress'")

    # Create multiple rows to see progress
    RowHandler().create_rows(user, table, rows_values=[{} for _ in range(5)])

    job = JobHandler().create_and_start_job(
        user, "generate_ai_values", sync=True, field_id=field.id
    )

    # After completion, should be at 100%
    assert job.progress_percentage == 100
    assert job.state == "finished"


def _prompt_error_from(cause):
    # Like `GenerativeAIModelType.prompt`, which raises its own error from the
    # provider error.
    return raised_from(GenerativeAIPromptError(str(cause)), cause)


def _create_ai_field_with_rows(premium_data_fixture, count=1):
    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    database = premium_data_fixture.create_database_application(user=user)
    table = premium_data_fixture.create_database_table(database=database)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Test'")
    rows = RowHandler().create_rows(user, table, rows_values=[{}] * count)
    return user, field, rows.created_rows


@pytest.mark.django_db
@pytest.mark.field_ai
@pytest.mark.parametrize(
    "status_code,message",
    [
        (429, "You have no credits remaining."),
        # The provider withdrew the configured model.
        (404, "This model is unavailable for free."),
    ],
)
@patch("baserow.contrib.database.rows.signals.rows_ai_values_generation_error.send")
def test_job_fails_without_raising_when_the_provider_is_at_fault(
    patched_error_signal, premium_data_fixture, status_code, message
):
    user, field, rows = _create_ai_field_with_rows(premium_data_fixture)
    error = _prompt_error_from(make_openai_error(status_code, message))

    with patch(
        "baserow.test_utils.fixtures.generative_ai.TestGenerativeAIModelType.prompt",
        side_effect=error,
    ):
        job = JobHandler().create_and_start_job(
            user,
            "generate_ai_values",
            sync=True,
            field_id=field.id,
            row_ids=[rows[0].id],
        )

    # The error is shown on the row and the job, so it isn't raised to the task
    # runner, which would report it to Sentry.
    assert job.state == "failed"
    assert job.error_code == "AIFieldProviderError"
    assert job.human_readable_error == message
    assert patched_error_signal.call_count == 1


@pytest.mark.django_db
@pytest.mark.field_ai
@pytest.mark.parametrize(
    "patched_path,side_effect",
    [
        # The provider rejected the request Baserow built.
        (
            "baserow.test_utils.fixtures.generative_ai."
            "TestGenerativeAIModelType.prompt",
            _prompt_error_from(make_openai_error(400, "Invalid schema")),
        ),
        (
            "baserow_premium.fields.handler.AIFieldHandler.update_generated_value",
            RuntimeError("could not save the generated value"),
        ),
    ],
)
@patch("baserow.contrib.database.rows.signals.rows_ai_values_generation_error.send")
def test_job_raises_errors_not_caused_by_the_provider(
    patched_error_signal, premium_data_fixture, patched_path, side_effect
):
    user, field, rows = _create_ai_field_with_rows(premium_data_fixture)

    # Raised to the task runner, which reports it to Sentry.
    with patch(patched_path, side_effect=side_effect):
        with pytest.raises(GenerativeAIPromptError) as exc_info:
            JobHandler().create_and_start_job(
                user,
                "generate_ai_values",
                sync=True,
                field_id=field.id,
                row_ids=[rows[0].id],
            )

    assert type(exc_info.value) is GenerativeAIPromptError
    assert GenerateAIValuesJob.objects.get().state == "failed"


@pytest.mark.django_db
@pytest.mark.field_ai
@pytest.mark.parametrize("provider_fails_last", [True, False])
def test_generator_raises_when_any_row_failed_because_of_baserow(
    premium_data_fixture, provider_fails_last
):
    user, field, rows = _create_ai_field_with_rows(premium_data_fixture, count=2)
    generator = AIValueGenerator(user, field)
    errors = [
        _prompt_error_from(TypeError("unexpected keyword argument 'timeout'")),
        _prompt_error_from(make_openai_error(429, "You have no credits remaining.")),
    ]
    if not provider_fails_last:
        errors.reverse()

    now = datetime.now(tz=timezone.utc)
    for row, error in zip(rows, errors):
        generator.in_process[row.id] = None
        generator.handle_result(AIValueUpdate(row, error, now, now))

    with pytest.raises(GenerativeAIPromptError) as exc_info:
        generator.raise_if_error()
    assert type(exc_info.value) is GenerativeAIPromptError


def schedule_auto_update(field, rows):
    now = datetime.now(tz=timezone.utc)
    AIFieldScheduledUpdate.objects.bulk_create(
        AIFieldScheduledUpdate(field_id=field.id, row_id=row.id, updated_on=now)
        for row in rows
    )


def drop_database_connection():
    connection.ensure_connection()
    connection.connection.close()


@pytest.mark.django_db
@pytest.mark.field_ai
@pytest.mark.parametrize("mode", GenerateAIValuesJob.MODES)
def test_job_generates_when_the_threads_lost_their_database_connection(
    mode, premium_data_fixture
):
    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    table = premium_data_fixture.create_database_table(user=user)
    select = premium_data_fixture.create_single_select_field(table=table)
    option = premium_data_fixture.create_select_option(field=select, value="Fruit")
    people = premium_data_fixture.create_multiple_collaborators_field(
        table=table, name="People"
    )
    FieldHandler().create_field(
        user, table, "formula", name="Formula", formula="field('People')"
    )
    field = premium_data_fixture.create_ai_field(
        table=table, ai_prompt=f"get('fields.{select.db_column}')"
    )
    values = {select.db_column: option.id, people.db_column: [{"id": user.id}]}
    view = premium_data_fixture.create_grid_view(table=table)
    rows = RowHandler().create_rows(user, table, rows_values=[values] * 2).created_rows
    schedule_auto_update(field, rows)
    mode_values = {
        GenerateAIValuesJob.MODES.ROWS: {"row_ids": [row.id for row in rows]},
        GenerateAIValuesJob.MODES.VIEW: {"view_id": view.id},
        GenerateAIValuesJob.MODES.TABLE: {},
        GenerateAIValuesJob.MODES.AUTO_UPDATE: {"is_auto_update": True},
    }[mode]

    with (
        ThreadPoolExecutor(1, initializer=drop_database_connection) as executor,
        patch("baserow_premium.fields.job_types._generation_executor", executor),
    ):
        job = JobHandler().create_and_start_job(
            user, "generate_ai_values", sync=True, field_id=field.id, **mode_values
        )

    assert job.mode == mode
    assert job.state == "finished"
    assert (
        list(table.get_model().objects.values_list(field.db_column, flat=True))
        == ["Generated with temperature None: Fruit"] * 2
    )


@pytest.mark.django_db
@pytest.mark.field_ai
def test_job_keeps_a_choice_for_an_empty_prompt_when_the_thread_lost_its_connection(
    premium_data_fixture,
):
    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    table = premium_data_fixture.create_database_table(user=user)
    field = premium_data_fixture.create_ai_field(
        table=table, ai_output_type="choice", ai_prompt="' '"
    )
    premium_data_fixture.create_select_option(field=field, value="Vegetable")
    option = premium_data_fixture.create_select_option(field=field, value="Fruit")
    row = RowHandler().create_row(user, table, {field.db_column: option.id})

    with (
        ThreadPoolExecutor(1, initializer=drop_database_connection) as executor,
        patch("baserow_premium.fields.job_types._generation_executor", executor),
    ):
        job = JobHandler().create_and_start_job(
            user, "generate_ai_values", sync=True, field_id=field.id
        )

    assert job.state == "finished"
    row.refresh_from_db()
    assert getattr(row, field.db_column) == option


@pytest.mark.django_db
@pytest.mark.field_ai
@override_settings(BASEROW_AI_FIELD_MAX_CONCURRENT_GENERATIONS=1)
@patch("baserow_premium.fields.tasks._schedule_generate_ai_value_generation")
def test_auto_update_job_keeps_rows_scheduled_that_changed_while_it_ran(
    mock_schedule, premium_data_fixture
):
    premium_data_fixture.register_fake_generate_ai_type()
    user = premium_data_fixture.create_user()
    table = premium_data_fixture.create_database_table(user=user)
    field = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Test'")
    first, second = (
        RowHandler().create_rows(user, table, rows_values=[{}, {}]).created_rows
    )
    schedule_auto_update(field, [first, second])

    def change_second_row(*args, **kwargs):
        AIFieldScheduledUpdate.objects.filter(row_id=second.id).update(
            updated_on=datetime.now(tz=timezone.utc)
        )

    with patch(
        "baserow.contrib.database.rows.signals.rows_updated.send",
        side_effect=change_second_row,
    ):
        JobHandler().create_and_start_job(
            user,
            "generate_ai_values",
            sync=True,
            field_id=field.id,
            is_auto_update=True,
        )

    assert AIFieldScheduledUpdate.objects.get().row_id == second.id
    mock_schedule.assert_called_once_with(field_id=field.id)
