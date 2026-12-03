import sys
import threading
from time import sleep
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.db import connection, transaction

import pytest

from baserow.contrib.database.export.models import ExportJob
from baserow.core.action.context import get_action_source, set_action_source
from baserow.core.jobs.constants import JOB_CANCELLED
from baserow.core.jobs.exceptions import (
    JobDoesNotExist,
    JobNotCancellable,
    MaxJobCountExceeded,
)
from baserow.core.jobs.handler import JobHandler
from baserow.core.jobs.models import Job
from baserow.core.jobs.registries import JobType, job_type_registry
from baserow.core.jobs.tasks import run_async_job


@pytest.mark.django_db
@pytest.mark.parametrize(
    "session_id,source,expected",
    [("session-1", None, "browser"), (None, "assistant", "assistant")],
)
@patch("baserow.core.jobs.handler.run_async_job")
def test_a_job_acts_from_the_channel_that_started_it(
    mock_run_async_job, data_fixture, session_id, source, expected
):
    data_fixture.register_temp_job_types()
    user = data_fixture.create_user(session_id=session_id)
    set_action_source(user, source)
    created = JobHandler().create_and_start_job(user, "tmp_job_type_1")
    job = Job.objects.select_related("user").get(id=created.id).specific
    seen = []

    with patch.object(
        job_type_registry.get("tmp_job_type_1"),
        "run",
        side_effect=lambda job, progress: seen.append(get_action_source(job.user)),
    ):
        JobHandler.run(job)

    assert seen == [expected]


@pytest.mark.django_db(transaction=True)
@patch("baserow.core.jobs.handler.run_async_job")
def test_create_and_start_job(mock_run_async_job, data_fixture):
    data_fixture.register_temp_job_types()

    user = data_fixture.create_user()

    job = JobHandler().create_and_start_job(user, "tmp_job_type_1")
    assert job.user_id == user.id
    assert job.progress_percentage == 0
    assert job.state == "pending"
    assert job.error == ""

    mock_run_async_job.delay.assert_called_once()
    args = mock_run_async_job.delay.call_args
    assert args[0][0] == job.id


@pytest.mark.django_db(transaction=True)
@patch("baserow.core.jobs.handler.run_async_job")
def test_create_and_start_job_with_system_exit(mock_run_async_job, data_fixture):
    data_fixture.register_temp_job_types()

    user = data_fixture.create_user()

    # Simulate a SystemExit during the delay call
    mock_run_async_job.delay.side_effect = lambda x: sys.exit(-1)

    with pytest.raises(SystemExit):
        JobHandler().create_and_start_job(user, "tmp_job_type_1")

    job = Job.objects.first()
    assert job.user_id == user.id
    assert job.progress_percentage == 0
    assert job.state == "failed"
    assert job.error == "-1"


@pytest.mark.django_db
def test_exceeding_max_job_count(data_fixture):
    data_fixture.register_temp_job_types()

    user = data_fixture.create_user()

    # Max count is 3 for this job type
    JobHandler().create_and_start_job(user, "tmp_job_type_2")
    JobHandler().create_and_start_job(user, "tmp_job_type_2")
    JobHandler().create_and_start_job(user, "tmp_job_type_2")

    with pytest.raises(MaxJobCountExceeded):
        JobHandler().create_and_start_job(user, "tmp_job_type_2")


@pytest.mark.django_db
def test_get_job(data_fixture):
    user = data_fixture.create_user()

    job_1 = data_fixture.create_fake_job(user=user, type="tmp_job_type_1")
    job_2 = data_fixture.create_fake_job(type="tmp_job_type_1")

    with pytest.raises(JobDoesNotExist):
        JobHandler.get_job(user, job_2.id)

    job = JobHandler.get_job(user, job_1.id)
    assert isinstance(job, Job)
    assert job.id == job_1.id


@pytest.mark.django_db
def test_job_progress_changed_bug_regression(data_fixture, mutable_job_type_registry):
    """
    Small regression test for an undefined variable in JobHandler.run
    """

    class IdlingJobType(JobType):
        type = "idling_job"
        model_class = Job

        def run(self, job, progress):
            return (
                job,
                progress,
            )

    mutable_job_type_registry.register(IdlingJobType())

    user = data_fixture.create_user()

    job_1 = data_fixture.create_fake_job(user=user, type=IdlingJobType.type)

    job, progress = JobHandler().run(job_1)

    assert job
    assert progress

    job.progress = 1
    job.save()
    progress.set_progress(1, None)
    assert job.progress == 1
    # in old code this will fail with UnboundLocalError
    progress.set_progress(1, None)


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_job_cancel_before_run(data_fixture, test_thread, mutable_job_type_registry):
    # marker that the job started
    m_start = threading.Event()

    # marker for job to stop
    m_set_stop = threading.Event()

    # marker that job finished
    m_end = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            m_start.set()
            m_set_stop.wait(0.5)
            progress.set_progress(10)
            m_end.set()

    jh = JobHandler()
    mutable_job_type_registry.register(IdlingJobType())

    user = data_fixture.create_user()
    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        job = jh.create_and_start_job(user, IdlingJobType.type, sync=False)
    assert job.user_id == user.id
    assert job.get_cached_progress_percentage() == 0
    assert job.pending
    assert job.error == ""
    with test_thread(run_async_job.apply, args=(job.id,)) as t:
        assert job.pending
        assert job.progress_percentage == 0
        jh.cancel_job(job)
        t.start()
        sleep(0.005)
        # Job.run should not be called so markers are not set
        assert not m_start.is_set()
        assert not m_end.is_set()

    job.refresh_from_db()
    assert job.cancelled, (
        job.get_cached_state(),
        job.state,
    )


@pytest.mark.django_db(transaction=True)
def test_job_cancel_before_run_calls_on_cancelled(
    data_fixture, mutable_job_type_registry
):
    on_cancelled_called = threading.Event()
    cancelled_job_ids = []

    class IdlingJobType(JobType):
        type = "idling_job_pre_cancel_cleanup"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            pytest.fail("The job should not run after being cancelled.")

        def on_cancelled(self, job):
            cancelled_job_ids.append(job.id)
            on_cancelled_called.set()

    jh = JobHandler()
    mutable_job_type_registry.register(IdlingJobType())

    user = data_fixture.create_user()
    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        job = jh.create_and_start_job(user, IdlingJobType.type, sync=False)

    jh.cancel_job(job)

    run_async_job(job.id)

    assert on_cancelled_called.is_set()
    assert cancelled_job_ids == [job.id]
    job.refresh_from_db()
    assert job.cancelled


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_job_cancel_when_running(data_fixture, test_thread, mutable_job_type_registry):
    # marker that the job started
    m_start = threading.Event()

    # marker for job to stop
    m_set_stop = threading.Event()

    # marker that job finished
    m_end = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            progress.set_progress(11)
            m_start.set()
            progress.set_progress(11)
            assert m_set_stop.wait(0.5)
            progress.set_progress(12)
            m_end.set()

    jh = JobHandler()

    mutable_job_type_registry.register(IdlingJobType())

    user = data_fixture.create_user()

    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        job = jh.create_and_start_job(user, IdlingJobType.type, sync=False)
    assert job.user_id == user.id
    assert job.get_cached_progress_percentage() == 0
    assert job.pending
    assert job.error == ""
    with test_thread(run_async_job.apply, args=(job.id,)) as t:
        assert job.pending
        assert job.get_cached_progress_percentage() == 0

        t.start()
        assert m_start.wait(0.5)
        assert job.started, job.get_cached_state()
        assert job.get_cached_progress_percentage() == 11, (
            job.get_cached_progress_percentage()
        )

        jh.cancel_job(job)
        m_set_stop.set()
        assert not m_end.wait(0.5)

    job.refresh_from_db()
    # progress percentage is set from model's state, not from cache,
    # so this is a different value than one set from .run method
    assert job.cancelled
    assert job.state == JOB_CANCELLED


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_job_cancel_failed(data_fixture, test_thread, mutable_job_type_registry):
    # marker that the job started
    m_start = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            m_start.set()
            raise ValueError()

    jh = JobHandler()
    mutable_job_type_registry.register(IdlingJobType())

    user = data_fixture.create_user()
    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        job = jh.create_and_start_job(user, IdlingJobType.type, sync=False)
    assert job.user_id == user.id
    assert job.get_cached_progress_percentage() == 0
    assert job.pending
    assert job.error == ""
    with test_thread(run_async_job.apply, args=(job.id,)) as t:
        assert job.pending
        assert job.get_cached_progress_percentage() == 0

        t.start()
        assert t.is_alive()
        assert m_start.wait(0.5)

    # a job failed, so we can't cancel it
    job.refresh_from_db()
    assert job.failed
    with pytest.raises(JobNotCancellable):
        jh.cancel_job(job)
    job.refresh_from_db()
    assert job.failed


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_job_cancel_finished(data_fixture, test_thread, mutable_job_type_registry):
    m_start = threading.Event()
    m_set_stop = threading.Event()
    m_end = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            m_start.set()
            assert m_set_stop.wait(0.5)
            m_end.set()

    jh = JobHandler()
    mutable_job_type_registry.register(IdlingJobType())

    user = data_fixture.create_user()
    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        job = jh.create_and_start_job(user, IdlingJobType.type, sync=False)
    assert job.user_id == user.id
    assert job.get_cached_progress_percentage() == 0
    assert job.pending
    assert job.error == ""
    with test_thread(run_async_job, job.id) as t:
        assert job.pending
        assert job.get_cached_progress_percentage() == 0

        t.start()
        assert t.is_alive()
        assert m_start.wait(0.5)
        m_set_stop.set()
        assert m_end.wait(0.5)

    job.refresh_from_db()
    with pytest.raises(JobNotCancellable):
        assert job.finished, job.get_cached_state()
        jh.cancel_job(job)


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_job_cancel_cancelled(data_fixture, test_thread, mutable_job_type_registry):
    m_start = threading.Event()
    m_set_stop = threading.Event()
    m_end = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            m_start.set()
            progress.set_progress(10)
            assert m_set_stop.wait(0.5)
            progress.set_progress(20)
            m_end.set()
            progress.set_progress(30)

    jh = JobHandler()
    mutable_job_type_registry.register(IdlingJobType())

    user = data_fixture.create_user()
    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        job = jh.create_and_start_job(user, IdlingJobType.type, sync=False)
    assert job.user_id == user.id
    assert job.get_cached_progress_percentage() == 0
    assert job.pending
    assert job.error == ""
    with test_thread(run_async_job, job.id) as t:
        assert job.pending
        assert job.get_cached_progress_percentage() == 0

        t.start()
        assert t.is_alive()
        assert m_start.wait(0.5)
        out = JobHandler.cancel_job(job)
        assert isinstance(out, Job)
        m_set_stop.set()

    job.refresh_from_db()
    assert job.cancelled, job.state
    out = JobHandler.cancel_job(job)
    # won't cancel already cancelled
    assert out is None


def create_pending_job(user, job_type):
    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        return JobHandler().create_and_start_job(user, job_type.type, sync=False)


@pytest.mark.django_db(transaction=True)
def test_job_cancel_ignores_is_cancellable_without_lock_on_cancel(
    data_fixture, mutable_job_type_registry
):
    class RefusingJobType(JobType):
        type = "refusing_job"
        model_class = Job

        def is_cancellable(self, job):
            return False

    mutable_job_type_registry.register(RefusingJobType())
    job = create_pending_job(data_fixture.create_user(), RefusingJobType)

    assert JobHandler.cancel_job(job) == job
    job.refresh_from_db()
    assert job.state == JOB_CANCELLED


@pytest.mark.django_db(transaction=True)
def test_job_cancel_with_lock_on_cancel_asks_the_job_type(
    data_fixture, mutable_job_type_registry
):
    class LockingJobType(JobType):
        type = "locking_job"
        model_class = Job
        lock_on_cancel = True

        def is_cancellable(self, job):
            return job.progress_percentage < 100

    mutable_job_type_registry.register(LockingJobType())
    job = create_pending_job(data_fixture.create_user(), LockingJobType)
    # Saved by the job after the instance was loaded.
    Job.objects.filter(id=job.id).update(progress_percentage=100)

    with pytest.raises(JobNotCancellable):
        JobHandler.cancel_job(job)
    assert not job.cancelled

    Job.objects.filter(id=job.id).update(progress_percentage=50)
    assert JobHandler.cancel_job(job) == job

    job = Job.objects.get(id=job.id)
    assert job.state == JOB_CANCELLED
    # Only the state is saved.
    assert job.progress_percentage == 50
    assert JobHandler.cancel_job(job) is None


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_job_cancel_with_lock_on_cancel_waits_for_the_locked_job(
    data_fixture, test_thread, mutable_job_type_registry
):
    locked = threading.Event()

    class LockingJobType(JobType):
        type = "locking_job"
        model_class = Job
        lock_on_cancel = True

        def is_cancellable(self, job):
            return job.progress_percentage < 100

    mutable_job_type_registry.register(LockingJobType())
    job = create_pending_job(data_fixture.create_user(), LockingJobType)

    def commit_while_locked():
        with transaction.atomic():
            JobHandler.lock_job(job)
            locked.set()
            sleep(0.3)
            Job.objects.filter(id=job.id).update(progress_percentage=100)
        connection.close()

    with test_thread(commit_while_locked) as t:
        t.start()
        assert locked.wait(1)
        # Waits for the commit, so that it's refused.
        with pytest.raises(JobNotCancellable):
            JobHandler.cancel_job(job)

    assert Job.objects.get(id=job.id).state != JOB_CANCELLED


@pytest.mark.django_db(transaction=True)
def test_job_with_lock_on_cancel_keeps_a_cancel_accepted_as_it_starts(
    data_fixture, mutable_job_type_registry
):
    cancelled_job_ids = []

    class LockingJobType(JobType):
        type = "locking_job"
        model_class = Job
        lock_on_cancel = True

        def run(self, job, progress):
            pytest.fail("The job should not run after being cancelled.")

        def on_cancelled(self, job):
            cancelled_job_ids.append(job.id)

    mutable_job_type_registry.register(LockingJobType())
    job = create_pending_job(data_fixture.create_user(), LockingJobType)

    is_cancelled = Job.cancelled.fget
    checks = []

    def cancel_after_the_cached_check(self):
        if not checks:
            # The worker's cached check passes, then the cancel commits before the
            # worker locks the row to save STARTED.
            checks.append(self.id)
            JobHandler.cancel_job(Job.objects.get(id=job.id))
            return False
        return is_cancelled(self)

    with patch.object(Job, "cancelled", property(cancel_after_the_cached_check)):
        run_async_job(job.id)

    assert cancelled_job_ids == [job.id]
    assert Job.objects.get(id=job.id).state == JOB_CANCELLED


@pytest.mark.django_db
def test_get_jobs_for_user_remains_scoped_to_owner(data_fixture):
    user_1 = data_fixture.create_user()
    user_2 = data_fixture.create_user()
    job_1 = data_fixture.create_fake_job(user=user_1)
    job_2 = data_fixture.create_fake_job(user=user_2)

    jobs = JobHandler.get_jobs_for_user(user_1, filter_states=None, filter_ids=None)
    assert [job.id for job in jobs] == [job_1.id]

    # Requesting another user's job by id must not expose it (owner-only default).
    jobs = JobHandler.get_jobs_for_user(
        user_1, filter_states=None, filter_ids=[job_1.id, job_2.id]
    )
    assert [job.id for job in jobs] == [job_1.id]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "principal_type", ["user_source", "anonymous", "unsaved", "none"]
)
def test_job_ownership_rejects_unsupported_principals(data_fixture, principal_type):
    """Ownership requires a saved Baserow user, even when numeric IDs collide."""
    owner = data_fixture.create_user()
    principals = {
        "user_source": data_fixture.create_user_source_user(user_id=owner.id),
        "anonymous": AnonymousUser(),
        "unsaved": get_user_model()(),
        "none": None,
    }
    principal = principals[principal_type]
    job = data_fixture.create_fake_job(user=owner)
    export = ExportJob.objects.create(user=owner, export_options={})

    for model, instance in [(Job, job), (ExportJob, export)]:
        with pytest.raises(JobDoesNotExist):
            JobHandler.get_job(principal, instance.id, job_model=model)
        assert not JobHandler.get_jobs_for_user(
            principal, None, [instance.id], base_model=model
        ).exists()
        assert JobHandler.get_job(owner, instance.id, job_model=model).id == instance.id
        with pytest.raises(JobDoesNotExist):
            JobHandler.get_job(data_fixture.create_user(), instance.id, job_model=model)
