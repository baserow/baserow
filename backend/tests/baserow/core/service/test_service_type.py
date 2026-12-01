from unittest.mock import MagicMock, Mock, PropertyMock

import pytest
from rest_framework.exceptions import PermissionDenied

from baserow.api.exceptions import RequestBodyValidationException
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.registries import ImportExportConfig
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.models import Service
from baserow.core.services.registries import ServiceType, service_type_registry
from baserow.core.trash.handler import TrashHandler
from baserow.test_utils.pytest_conftest import FakeDispatchContext
from baserow_premium.integrations.local_baserow.service_types import DispatchResult


@pytest.mark.django_db
@pytest.mark.parametrize("exclude_sensitive_data", [True, False])
def test_service_export_redacts_sensitive_scalars(data_fixture, exclude_sensitive_data):
    """The shared export path redacts SMTP content only when requested."""

    values = {
        "from_email": "'sender@example.com'",
        "from_name": "'Billing'",
        "to_emails": "'recipient@example.com'",
        "cc_emails": "'cc@example.com'",
        "bcc_emails": "'bcc@example.com'",
        "subject": "'Your invoice'",
        "body": "'Account 1234 is overdue'",
    }
    service = data_fixture.create_core_smtp_email_service(
        integration=None, body_type="plain", **values
    )
    exported = ServiceHandler().export_service(
        service,
        import_export_config=ImportExportConfig(
            include_permission_data=False, exclude_sensitive_data=exclude_sensitive_data
        ),
    )

    assert exported["type"] == "smtp_email"
    assert exported["body_type"] == "plain"
    for prop_name, formula in values.items():
        if exclude_sensitive_data:
            assert exported[prop_name] is None
        else:
            assert exported[prop_name]["formula"] == formula
        assert getattr(service, prop_name)["formula"] == formula


@pytest.mark.django_db
@pytest.mark.parametrize(
    "formula,mode,kept",
    [
        ("get('tool_input.recipient')", "simple", True),
        ("get('previous_node.1.email')", "advanced", True),
        ('GET("tool_input.recipient")', "simple", True),
        (" ( get('tool_input.recipient') ) ", "simple", True),
        ("concat('Dear ', get('tool_input.name'))", "simple", False),
        ("get(concat('tool_input.', 'name'))", "advanced", False),
        ("get('tool_input.recipient')", "raw", False),
        ("'recipient@example.com'", "simple", False),
        ("get('jane@example.com')", "advanced", False),
        ("get('sk-live-abc123')", "advanced", False),
        ("get('", "advanced", False),
        ("", "simple", False),
    ],
)
def test_service_export_keeps_sensitive_formulas_that_only_reference_data(
    data_fixture, formula, mode, kept
):
    """
    A field that only points at other data carries nothing of its own, so a
    workspace export keeps it. Anything with literal text is still left out.
    """

    formula_object = BaserowFormulaObject.create(formula, mode=mode)
    smtp = data_fixture.create_core_smtp_email_service(to_emails=formula_object)
    http = data_fixture.create_core_http_request_service(body_content=formula_object)
    for related in (http.headers, http.query_params, http.form_data):
        related.create(key="key", value=formula_object)
    config = ImportExportConfig(
        include_permission_data=False, exclude_sensitive_data=True
    )
    expected = formula_object if kept else None

    exported_smtp = ServiceHandler().export_service(smtp, import_export_config=config)
    exported_http = ServiceHandler().export_service(http, import_export_config=config)

    assert exported_smtp["to_emails"] == expected
    assert exported_http["body_content"] == expected
    for prop_name in ("headers", "query_params", "form_data"):
        [row] = exported_http[prop_name]
        assert row["key"] == "key"
        assert row["value"] == expected


def test_service_type_is_active_by_default(mocker):
    mocker.patch.object(ServiceType, "model_class", Service, create=True)
    service_type = ServiceType()
    workspace = Mock()

    assert service_type.is_deactivated(workspace) is False
    service_type.raise_if_deactivated(workspace)


def test_service_type_raise_if_deactivated(mocker):
    mocker.patch.object(ServiceType, "model_class", Service, create=True)
    service_type = ServiceType()
    workspace = Mock()
    is_deactivated = mocker.patch.object(
        service_type, "is_deactivated", return_value=True
    )

    with pytest.raises(PermissionDenied, match="This service type is deactivated"):
        service_type.raise_if_deactivated(workspace)

    is_deactivated.assert_called_once_with(workspace)


def test_service_type_get_schema_name():
    mock_service = Mock(id=123)
    service_type_cls = ServiceType
    service_type_cls.model_class = Mock()
    assert service_type_cls().get_schema_name(mock_service) == "Service123Schema"


def test_service_type_generate_schema():
    mock_service = Mock(id=123)
    service_type_cls = ServiceType
    service_type_cls.model_class = Mock()
    assert service_type_cls().generate_schema(mock_service) is None


@pytest.mark.parametrize(
    "row,field_names,updated_row",
    [
        (
            {"id": 1, "order": "1.000", "field_100": "foo"},
            ["field_100"],
            {"field_100": "foo"},
        ),
        (
            {"id": 1, "order": "1.000", "field_100": "foo"},
            ["field_99", "field_100", "field_101"],
            {"field_100": "foo"},
        ),
        (
            {
                "id": 2,
                "order": "1.000",
                "field_200": {"id": 500, "value": "Delhi", "color": "dark-blue"},
            },
            ["field_200"],
            {"field_200": {"id": 500, "value": "Delhi", "color": "dark-blue"}},
        ),
        # Expect an empty dict because field_names is empty
        (
            {"id": 4, "order": "1.000", "field_300": "foo"},
            [],
            {},
        ),
        # Expect an empty dict because field_names doesn't contain "field_400"
        (
            {"id": 3, "order": "1.000", "field_400": "foo"},
            ["field_301"],
            {},
        ),
        # Expect an empty dict because field_names doesn't contain "field_500"
        (
            # Multiple select will appear as a nested dict
            {
                "id": 5,
                "order": "1.000",
                "field_500": {"id": 501, "value": "Delhi", "color": "dark-blue"},
            },
            [],
            {},
        ),
        # Expect an empty dict because field_names doesn't contain "field_500"
        (
            {
                "id": 5,
                "order": "1.000",
                "field_500": {"id": 501, "value": "Delhi", "color": "dark-blue"},
            },
            ["field_502"],
            {},
        ),
    ],
)
def test_service_type_remove_unused_field_names(row, field_names, updated_row):
    """
    Test the remove_unused_field_names() method.

    Given a dispatched row, it should a modified version of the row.

    The method should only return the row contents if its key exists in the
    field_names list.
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = Mock()

    result = service_type_cls().remove_unused_field_names(row, field_names)

    assert result == updated_row


@pytest.mark.django_db
def test_service_type_prepare_values(data_fixture):
    user = data_fixture.create_user()
    service_type_cls = ServiceType
    service_type_cls.model_class = Mock()

    application_a = data_fixture.create_builder_application(user=user)
    integration_a = data_fixture.create_local_baserow_integration(
        application=application_a
    )
    instance = Service.objects.create(integration=integration_a)
    integration_c = data_fixture.create_local_baserow_integration(
        application=application_a
    )

    # Unknown integrations throw a validation error.
    with pytest.raises(RequestBodyValidationException) as exc:
        service_type_cls().prepare_values({"integration_id": 9999999999999999}, user)
    assert exc.value.detail["detail"]["integration_id"][0]["detail"] == (
        "The integration with ID 9999999999999999 does not exist."
    )

    # The PATCHed integration does belong to the same application as the current one.
    assert service_type_cls().prepare_values(
        {"integration_id": integration_c.id}, user, instance
    ) == {"integration": integration_c}

    # We are creating a new service with an integration
    assert service_type_cls().prepare_values(
        {"integration_id": integration_c.id}, user
    ) == {"integration": integration_c}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "field_names,expected_field_names",
    [
        (
            {"external": {}},
            [],
        ),
        (
            {"external": {100: ["field_123"]}},
            ["field_123"],
        ),
    ],
)
def test_dispatch_passes_field_names(field_names, expected_field_names):
    """
    Test the base implementation of dispatch(). Ensure it passes field_names
    to dispatch_transform().
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    service_type.resolve_service_formulas = MagicMock()
    mock_data = MagicMock()
    service_type.dispatch_data = MagicMock(return_value=mock_data)
    service_type.dispatch_transform = MagicMock()

    mock_service = MagicMock()
    type(mock_service).id = PropertyMock(return_value=100)
    mock_dispatch_context = MagicMock()

    mock_dispatch_context.public_allowed_properties = field_names
    mock_dispatch_context.use_sample_data = False

    service_type.dispatch(mock_service, mock_dispatch_context)

    service_type.dispatch_transform.assert_called_once_with(mock_data)


def test_extract_properties():
    """Test the base implementation of extract_properties()."""

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    mock_service = MagicMock()
    result = service_type.extract_properties(mock_service, ["foo"])

    assert result == ["foo"]
    assert service_type.extract_properties(mock_service, []) == []


def test_get_sample_data():
    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()
    service = MagicMock()
    service.sample_data = {"foo": "bar"}

    dispatch_context = FakeDispatchContext()

    result = service_type.get_sample_data(service, dispatch_context)

    assert result == {"foo": "bar"}


def test_get_sample_data_with_error_sentinel():
    """
    The `{"_error": ...}` sentinel stored by a failed simulated dispatch is not
    replayable sample data, so `get_sample_data` should return `None`.
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()
    service = MagicMock()
    service.sample_data = {"_error": "Something went wrong"}

    dispatch_context = FakeDispatchContext()

    assert service_type.get_sample_data(service, dispatch_context) is None


def test_dispatch_returns_sample_data_when_simulated():
    """
    Ensure that when dispatch_context.is_simulated is True, the cached sample
    data is returned.
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    service_type.get_sample_data = MagicMock(return_value={"data": {"foo": "bar"}})
    service_type.dispatch_data = MagicMock()
    service_type.dispatch_transform = MagicMock()

    mock_service = MagicMock()

    dispatch_context = FakeDispatchContext(use_sample_data=True)

    result = service_type.dispatch(mock_service, dispatch_context)

    service_type.dispatch_data.assert_not_called()
    service_type.dispatch_transform.assert_not_called()
    service_type.get_sample_data.assert_called_with(mock_service, dispatch_context)

    assert result.data == {"foo": "bar"}


@pytest.mark.django_db
def test_dispatch_calls_before_dispatch_hook():
    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()
    service_type.resolve_service_formulas = MagicMock(return_value={})
    service_type.dispatch_data = MagicMock()
    service_type.dispatch_transform = MagicMock()
    service_type.before_dispatch = MagicMock()

    service = MagicMock()
    dispatch_context = FakeDispatchContext(use_sample_data=False)

    service_type.dispatch(service, dispatch_context)

    service_type.before_dispatch.assert_called_once_with(service, dispatch_context)


@pytest.mark.django_db
@pytest.mark.parametrize("carried_for,resolves", [(1, False), (2, True)])
def test_dispatch_only_resolves_formulas_the_context_does_not_carry(
    carried_for, resolves
):
    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()
    service_type.resolve_service_formulas = MagicMock(return_value={"body": "new"})
    service_type.dispatch_data = MagicMock()
    service_type.dispatch_transform = MagicMock()

    service = MagicMock(id=1)
    dispatch_context = FakeDispatchContext(use_sample_data=False)
    dispatch_context.resolved_values = {carried_for: {"body": "shown"}}

    service_type.dispatch(service, dispatch_context)

    assert service_type.resolve_service_formulas.called is resolves
    service_type.dispatch_data.assert_called_once_with(
        service, {"body": "new" if resolves else "shown"}, dispatch_context
    )


@pytest.mark.django_db
def test_dispatch_even_if_simulated_when_updated():
    """
    Ensure that when dispatch_context.is_simulated is True, the cached sample
    data is returned.
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    service_type.get_sample_data = MagicMock(return_value={"data": {"foo": "bar"}})
    service_type.dispatch_data = MagicMock(return_value={"data": {"other": "data"}})
    service_type.dispatch_transform = MagicMock(
        return_value=DispatchResult(data={"someother": "data"})
    )

    mock_service = MagicMock()

    dispatch_context = FakeDispatchContext(
        use_sample_data=True, update_sample_data_for=[mock_service]
    )

    result = service_type.dispatch(mock_service, dispatch_context)

    service_type.dispatch_data.assert_called()
    service_type.dispatch_transform.assert_called()
    service_type.get_sample_data.assert_not_called()

    assert result.data == {"someother": "data"}


@pytest.mark.django_db
def test_dispatch_even_if_simulated_without_sample_data():
    """
    Ensure that when dispatch_context.is_simulated is True, the cached sample
    data is returned.
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    service_type.get_sample_data = MagicMock(return_value=None)
    service_type.dispatch_data = MagicMock(return_value={"data": {"other": "data"}})
    service_type.dispatch_transform = MagicMock(
        return_value=DispatchResult(data={"someother": "data"})
    )

    mock_service = MagicMock()

    dispatch_context = FakeDispatchContext(use_sample_data=True)

    result = service_type.dispatch(mock_service, dispatch_context)

    service_type.dispatch_data.assert_called()
    service_type.dispatch_transform.assert_called()
    service_type.get_sample_data.assert_called_once()

    assert result.data == {"someother": "data"}


@pytest.mark.django_db
def test_dispatch_even_if_simulated_with_error_sample_data():
    """
    Ensure that when the stored sample data is the `{"_error": ...}` sentinel
    from a previously failed simulated dispatch, the service is dispatched
    again instead of replaying the sentinel (which would raise a TypeError).
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    service_type.dispatch_data = MagicMock(return_value={"data": {"other": "data"}})
    service_type.dispatch_transform = MagicMock(
        return_value=DispatchResult(data={"someother": "data"})
    )

    mock_service = MagicMock()
    mock_service.sample_data = {"_error": "Something went wrong"}

    dispatch_context = FakeDispatchContext(use_sample_data=True)

    result = service_type.dispatch(mock_service, dispatch_context)

    service_type.dispatch_data.assert_called()
    service_type.dispatch_transform.assert_called()

    assert result.data == {"someother": "data"}


@pytest.mark.django_db
@pytest.mark.parametrize("keep_sample_data_on_error", [True, False])
def test_dispatch_failure_when_updating_sample_data(keep_sample_data_on_error):
    """
    A failed dispatch that updates the sample data stores the error sentinel,
    unless the context asks to keep the sample data the service already had.
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    service_type.resolve_service_formulas = MagicMock(return_value={})
    service_type.dispatch_data = MagicMock(side_effect=ValueError("Boom"))

    mock_service = MagicMock()
    mock_service.sample_data = {"data": {"previous": "data"}}

    dispatch_context = FakeDispatchContext(
        use_sample_data=True,
        update_sample_data_for=[mock_service],
        keep_sample_data_on_error=keep_sample_data_on_error,
    )

    with pytest.raises(ValueError):
        service_type.dispatch(mock_service, dispatch_context)

    if keep_sample_data_on_error:
        assert mock_service.sample_data == {"data": {"previous": "data"}}
        mock_service.save.assert_not_called()
    else:
        assert mock_service.sample_data == {"_error": "Boom"}
        mock_service.save.assert_called_once()


@pytest.mark.django_db
def test_dispatch_keeps_sample_data_when_saving_new_sample_data_fails():
    """
    When the new sample data can't be saved and the context asks to keep the
    previous sample data, the service is left with the sample data it had.
    """

    service_type_cls = ServiceType
    service_type_cls.model_class = MagicMock()
    service_type = service_type_cls()

    service_type.resolve_service_formulas = MagicMock(return_value={})
    service_type.dispatch_data = MagicMock(return_value={"new": "data"})
    service_type.dispatch_transform = MagicMock(
        return_value=DispatchResult(data={"new": "data"})
    )

    mock_service = MagicMock()
    mock_service.sample_data = {"data": {"previous": "data"}}
    mock_service.save.side_effect = ValueError("Rejected")

    dispatch_context = FakeDispatchContext(
        use_sample_data=True,
        update_sample_data_for=[mock_service],
        keep_sample_data_on_error=True,
    )

    with pytest.raises(ValueError):
        service_type.dispatch(mock_service, dispatch_context)

    assert mock_service.sample_data == {"data": {"previous": "data"}}
    mock_service.save.assert_called_once()


def test_dispatch_context_actor_defaults_to_none():
    from baserow.test_utils.pytest_conftest import FakeDispatchContext

    assert FakeDispatchContext().actor is None


@pytest.mark.django_db
def test_dispatch_context_actor_survives_clone(data_fixture):
    from baserow.test_utils.pytest_conftest import FakeDispatchContext

    user = data_fixture.create_user()
    dispatch_context = FakeDispatchContext(actor=user)

    assert dispatch_context.actor == user
    assert dispatch_context.clone().actor == user


@pytest.mark.django_db
def test_dispatch_context_without_actor_in_own_properties_clones_without_one(
    data_fixture,
):
    from baserow.test_utils.pytest_conftest import FakeDispatchContext

    class StrictDispatchContext(FakeDispatchContext):
        """A context that neither lists `actor` nor accepts it as a kwarg."""

        own_properties = ["context"]

        def __init__(self, context=None):
            super().__init__(context=context or {})

    dispatch_context = StrictDispatchContext()
    dispatch_context.actor = data_fixture.create_user()

    assert dispatch_context.clone().actor is None


@pytest.mark.django_db
def test_service_type_check_integration(data_fixture):
    service_type = service_type_registry.get("local_baserow_list_rows")
    application = data_fixture.create_builder_application()
    integration = data_fixture.create_local_baserow_integration(application=application)
    other_application = data_fixture.create_builder_application()
    other_application_integration = data_fixture.create_local_baserow_integration(
        application=other_application
    )
    other_type_integration = data_fixture.create_smtp_integration(
        application=application
    )

    # No integration, or one of the right type in the same application, passes.
    service_type.check_integration(application, {})
    service_type.check_integration(application, {"integration": None})
    service_type.check_integration(application, {"integration": integration})

    for mismatched, detail in [
        (
            other_application_integration,
            f"The integration with ID {other_application_integration.id} does not "
            "exist.",
        ),
        (
            other_type_integration,
            f"The integration with ID {other_type_integration.id} is not a "
            "local_baserow integration.",
        ),
    ]:
        with pytest.raises(RequestBodyValidationException) as exc:
            service_type.check_integration(application, {"integration": mismatched})
        assert exc.value.detail["detail"]["integration_id"] == [
            {"detail": detail, "code": "invalid_integration"}
        ]


@pytest.mark.django_db
@pytest.mark.parametrize("trashed", [False, True])
def test_service_type_resolve_integration_answers_another_application_as_missing(
    data_fixture, trashed
):
    service_type = service_type_registry.get("local_baserow_list_rows")
    user = data_fixture.create_user()
    application = data_fixture.create_builder_application(user=user)
    integration = data_fixture.create_local_baserow_integration(application=application)
    other_user = data_fixture.create_user()
    other_application = data_fixture.create_builder_application(user=other_user)
    other_integration = data_fixture.create_local_baserow_integration(
        application=other_application
    )
    if trashed:
        TrashHandler.trash(
            other_user,
            other_application.workspace,
            other_application,
            other_integration,
        )
    missing_id = 9999999999999999

    # An integration of the application is resolved, and nothing is left to resolve
    # when no ID is given.
    assert service_type.resolve_integration(
        application, {"integration_id": integration.id, "table_id": 1}
    ) == {"integration": integration, "table_id": 1}
    assert service_type.resolve_integration(application, {"table_id": 1}) == {
        "table_id": 1
    }

    details = {}
    for integration_id in [other_integration.id, missing_id]:
        with pytest.raises(RequestBodyValidationException) as exc:
            service_type.resolve_integration(
                application, {"integration_id": integration_id}
            )
        details[integration_id] = exc.value.detail["detail"]["integration_id"]

    # The two answers differ only by the ID that was asked for.
    assert details[other_integration.id] == [
        {
            "detail": f"The integration with ID {other_integration.id} does not exist.",
            "code": "invalid_integration",
        }
    ]
    assert details[missing_id] == [
        {
            "detail": f"The integration with ID {missing_id} does not exist.",
            "code": "invalid_integration",
        }
    ]
