import json
from collections.abc import Iterable
from copy import deepcopy
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from django.conf import settings
from django.core import cache
from django.db import transaction
from django.db.utils import OperationalError

from loguru import logger

from baserow.config.celery import app
from baserow.contrib.database.webhooks.exceptions import WebhookPayloadTooLarge
from baserow.contrib.database.webhooks.notification_types import (
    WebhookPayloadTooLargeNotificationType,
)
from baserow.core.encryption import DecryptionError, decrypt
from baserow.core.redis import RedisQueue

if TYPE_CHECKING:
    from requests import PreparedRequest, Response

    from .models import TableWebhook


def get_queue(webhook_id):
    queue_key = f"webhook_{webhook_id}_queue"
    redis_connection = cache.cache.client.get_client()
    return RedisQueue(
        queue_key,
        redis_connection,
        max_length=settings.BASEROW_MAX_WEBHOOK_CALLS_IN_QUEUE_PER_WEBHOOK,
    )


def enqueue_webhook_task(webhook_id, event_id, args, kwargs):
    queue = get_queue(webhook_id)
    result = queue.enqueue_task({"args": args, "kwargs": kwargs})

    if result is False:
        logger.warning(
            f"Webhook call {event_id} is not enqueued because webhook id "
            f"{webhook_id} reached the limit of {queue.max_length}."
        )


def clear_webhook_queue(webhook_id):
    queue = get_queue(webhook_id)
    queue.clear()


def schedule_next_task_in_queue(webhook_id):
    next_task = get_queue(webhook_id).get_and_pop_next()
    if next_task:
        call_webhook.delay(*next_task["args"], **next_task["kwargs"])


def delivery_context(webhook_id: int, event_id: str, event_type: str) -> str:
    return f"database.webhook.delivery.v1:{webhook_id}:{event_id}:{event_type}"


@app.task(
    bind=True,
    max_retries=settings.BASEROW_WEBHOOKS_MAX_RETRIES_PER_CALL,
    queue="export",
)
def call_webhook(
    self,
    webhook_id: int,
    event_id: str,
    event_type: str,
    method: str | None = None,
    url: str | None = None,
    headers: dict | None = None,
    payload: dict | None = None,
    retries: int = 0,
    *,
    delivery: str | None = None,
    **kwargs: dict,
):
    """
    Deliver one event at a time per webhook, queueing concurrent calls in Redis.

    :param delivery: Encrypted method, URL and headers. Keep it intact on retries and
        subsequent pages.
    :param method: Scheduled method for calls from 3.0.3. TODO ZDM: remove it, url and
        headers in the next release.
    :param url: Scheduled destination for calls from 3.0.3.
    :param headers: Scheduled headers for calls from 3.0.3.
    :param retries: Retry count across both Celery and the per-webhook queue.
    """

    from .models import TableWebhook
    from .registries import webhook_event_type_registry

    if self.request.retries > retries:
        retries = self.request.retries

    try:
        with transaction.atomic():
            try:
                webhook = TableWebhook.objects.select_for_update(
                    of=("self",), nowait=True
                ).get(id=webhook_id, active=True)
            except TableWebhook.DoesNotExist:
                # If the webhook has been deleted or disabled while executing, we don't
                # want to continue making calls the URL because we can't update the
                # state of the webhook. We're also clearing the queue because the
                # other calls don't have to be executed anymore.
                transaction.on_commit(lambda: clear_webhook_queue(webhook_id))
                return
            except OperationalError as e:
                if "could not obtain lock" in e.args[0]:
                    # If a lock could not be obtained, it means that another call for
                    # this webhook is being made at the moment. In that case,
                    # we'll enqueue the webhook call, so that it's executed later.
                    # This makes sure that only a maximum one webhook call is
                    # triggered concurrently.
                    args = self.request.args
                    kwargs = self.request.kwargs
                    enqueue_webhook_task(webhook_id, event_id, args, kwargs)
                    return
                else:
                    raise e

            transaction.on_commit(lambda: schedule_next_task_in_queue(webhook_id))
            if delivery is not None:
                context = delivery_context(webhook_id, event_id, event_type)
                try:
                    scheduled = json.loads(decrypt(delivery, context))
                except DecryptionError:
                    log_webhook_call(
                        webhook,
                        event_id,
                        event_type,
                        payload,
                        "The queued webhook settings can't be decrypted. Check the encryption keys.",
                        skipped=True,
                    )
                    return
            else:
                scheduled = {"method": method, "url": url, "headers": headers}

            # Paginate the payload if necessary and enqueue the remaining data.
            webhook_event_type = webhook_event_type_registry.get(event_type)
            try:
                payload, remaining = webhook_event_type.paginate_payload(
                    webhook, event_id, deepcopy(payload)
                )
            except WebhookPayloadTooLarge:
                success = True  # We don't want to retry this call, because it will fail again.
                transaction.on_commit(
                    lambda: (
                        WebhookPayloadTooLargeNotificationType.notify_admins_in_workspace(
                            webhook, event_id
                        )
                    )
                )
            else:
                success = make_request_and_save_result(
                    webhook,
                    event_id,
                    event_type,
                    scheduled["method"],
                    scheduled["url"],
                    scheduled["headers"],
                    payload,
                )
                # enqueue the next call if there is still remaining payload
                if success and remaining:
                    kwargs = {
                        "webhook_id": webhook_id,
                        "event_id": event_id,
                        "event_type": event_type,
                        "method": method,
                        "url": url,
                        "headers": headers,
                        "payload": remaining,
                        "retries": 0,
                        "delivery": delivery,
                    }
                    enqueue_webhook_task(webhook_id, event_id, (), kwargs)

    except Exception as e:
        # If something else fails, then we don't want to block the webhook call
        # queue, so we'll delay the next task.
        schedule_next_task_in_queue(webhook_id)
        raise e

    # This part must be outside of the transaction block, otherwise it could cause
    # the transaction to rollback when the retry exception is raised, and we don't want
    # that to happen.
    if not success and retries < settings.BASEROW_WEBHOOKS_MAX_RETRIES_PER_CALL:
        # If the task is still operating within the max retries per call limit, then we
        # want to retry the task with an exponential backoff. If there are other
        # webhook calls in the webhook task queue (not the Celery queue), it could be
        # that the task is placed at the end of the queue.
        kwargs = self.request.kwargs or {}
        kwargs["retries"] = retries + 1
        self.retry(countdown=2**retries, kwargs=kwargs)


def make_request_and_save_result(
    webhook,
    event_id: str,
    event_type: str,
    method: str,
    url: str,
    headers: dict[str, str],
    payload: dict,
) -> bool:
    """
    Makes the call with the settings it was scheduled with, and logs it.

    :return: Whether the call is done. A failed request isn't, so it's retried.
    """

    from requests import RequestException
    from requests.exceptions import InvalidHeader

    from advocate import UnacceptableAddressException

    from .handler import WebhookHandler
    from .notification_types import WebhookDeactivatedNotificationType

    handler = WebhookHandler()
    user_header_names = (
        headers.keys() - handler.get_headers(event_type, event_id).keys()
    )

    request = None
    response = None
    success = False
    error = ""

    try:
        request, response = handler.make_request(method, url, headers, payload)
        success = response.ok
    except InvalidHeader:
        # The message of the exception contains the value.
        error = "The call wasn't made because the value of a header is invalid."
    except RequestException as exception:
        request = exception.request
        response = exception.response
        error = str(exception)
    except UnacceptableAddressException as exception:
        error = f"UnacceptableAddressException: {exception}"

    log_webhook_call(
        webhook,
        event_id,
        event_type,
        payload,
        error,
        request,
        response,
        user_header_names,
        called_url=url,
    )

    if success:
        if webhook.failed_triggers != 0:
            # If the call was successful and failed triggers had been increased
            # in the past, we can safely reset it to 0 again to prevent
            # deactivation of the webhook.
            webhook.failed_triggers = 0
            webhook.save()
    elif (
        webhook.failed_triggers
        < settings.BASEROW_WEBHOOKS_MAX_CONSECUTIVE_TRIGGER_FAILURES
    ):
        # If the task has reached the maximum amount of failed calls, we're
        # going to give up and increase the total failed triggers of the webhook
        # if we're still operating within the limits of the max consecutive
        # trigger failures.
        webhook.failed_triggers += 1
        webhook.save()
    else:
        # If webhook has reached the maximum amount of failed triggers, we're
        # going to deactivate it because we can reasonably assume that the
        # target doesn't listen anymore. At this point we've tried 8 * 10 times.
        # The user can manually activate it again when it's fixed.
        webhook.active = False
        webhook.save()

        # Send a notification to the workspace admins that the webhook was
        # deactivated.
        transaction.on_commit(
            lambda: WebhookDeactivatedNotificationType.notify_admins_in_workspace(
                webhook
            )
        )

    return success


def log_webhook_call(
    webhook: "TableWebhook",
    event_id: str,
    event_type: str,
    payload: dict,
    error: str,
    request: "PreparedRequest | None" = None,
    response: "Response | None" = None,
    hidden_headers: Iterable[str] = (),
    *,
    called_url: str = "",
    skipped: bool = False,
) -> None:
    """
    Stores a call in the log that users see, also when it couldn't be made.

    :param hidden_headers: The names of the headers whose value is left out.
    :param skipped: Whether to also warn in the server logs.
    """

    from .handler import WebhookHandler
    from .models import TableWebhookCall

    if skipped:
        logger.warning("Webhook {} wasn't called: {}", webhook.id, error)
    handler = WebhookHandler()
    TableWebhookCall.objects.update_or_create(
        event_id=event_id,
        batch_id=payload.get("batch_id"),
        event_type=event_type,
        webhook=webhook,
        defaults={
            "called_time": datetime.now(tz=timezone.utc),
            "called_url": called_url,
            "request": handler.format_request(request, hidden_headers=hidden_headers)
            if request is not None
            else None,
            "response": handler.format_response(response)
            if response is not None
            else None,
            "response_status": response.status_code if response is not None else None,
            "error": error,
        },
    )
    handler.clean_webhook_calls(webhook)
