from unittest.mock import Mock

from django.contrib.contenttypes.models import ContentType
from django.db.models.signals import post_delete

import pytest

from baserow.contrib.integrations.slack.models import SlackWriteMessageService
from baserow.core.db import specific_iterator
from baserow.core.services.models import Service


@pytest.mark.django_db
def test_a_proxy_type_gets_its_own_content_type(data_fixture):
    service = data_fixture.create_slack_write_message_service()

    assert service.content_type == ContentType.objects.get_for_model(
        SlackWriteMessageService, for_concrete_model=False
    )
    assert Service.objects.get(id=service.id).specific_class is (
        SlackWriteMessageService
    )


@pytest.mark.django_db
def test_the_specific_proxy_instance_costs_no_query(
    data_fixture, django_assert_num_queries
):
    service = data_fixture.create_slack_write_message_service(channel="general")
    base = Service.objects.get(id=service.id)
    base.specific_class  # noqa: B018 the content type is cached by Django.

    with django_assert_num_queries(0):
        specific = base.specific

    assert isinstance(specific, SlackWriteMessageService)
    assert specific.channel == "general"
    # The base instance is left as it was.
    assert type(base) is Service


@pytest.mark.django_db
def test_specific_iterator_resolves_proxies_without_a_query(
    data_fixture, django_assert_num_queries
):
    first = data_fixture.create_slack_write_message_service(channel="a")
    second = data_fixture.create_slack_write_message_service(channel="b")
    queryset = Service.objects.filter(id__in=[first.id, second.id]).order_by("id")

    with django_assert_num_queries(1):
        services = specific_iterator(queryset)

    assert [type(s) for s in services] == [SlackWriteMessageService] * 2
    assert [s.channel for s in services] == ["a", "b"]


@pytest.mark.django_db
def test_a_proxy_manager_only_returns_its_own_type(data_fixture):
    slack = data_fixture.create_slack_write_message_service()
    data_fixture.create_core_http_request_service()

    assert list(SlackWriteMessageService.objects.values_list("id", flat=True)) == [
        slack.id
    ]
    assert SlackWriteMessageService.objects_and_trash.count() == 1
    assert Service.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_deleting_a_proxy_also_signals_its_concrete_model(data_fixture):
    service = data_fixture.create_slack_write_message_service()
    received = Mock()
    post_delete.connect(received, sender=Service, dispatch_uid="test_proxy_delete")

    try:
        service.delete()
    finally:
        post_delete.disconnect(sender=Service, dispatch_uid="test_proxy_delete")

    received.assert_called_once()
    assert received.call_args.kwargs["instance"].id == service.id
