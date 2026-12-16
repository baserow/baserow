import uuid

from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest

import pytest

from baserow.contrib.builder.data_sources.builder_dispatch_context import (
    BuilderDispatchContext,
)
from baserow.contrib.builder.elements.models import Element
from baserow.contrib.builder.elements.registries import element_type_registry
from baserow.contrib.builder.workflow_actions.exceptions import (
    BuilderWorkflowActionCannotBeDispatched,
    InvalidWorkflowActionEvent,
)
from baserow.contrib.builder.workflow_actions.models import (
    BuilderWorkflowAction,
    EventTypes,
)
from baserow.contrib.builder.workflow_actions.registries import (
    builder_workflow_action_type_registry,
)
from baserow.contrib.builder.workflow_actions.service import (
    BuilderWorkflowActionService,
)
from baserow.contrib.builder.workflow_actions.workflow_action_types import (
    CreateRowWorkflowActionType,
    NotificationWorkflowActionType,
)
from baserow.core.exceptions import PermissionDenied, UserNotInWorkspace


@pytest.mark.django_db
@pytest.mark.parametrize(
    "element_type,event",
    [
        ("button", EventTypes.CLICK),
        ("heading", EventTypes.CLICK),
        ("text", EventTypes.CLICK),
        ("image", EventTypes.CLICK),
        ("column", EventTypes.CLICK),
        ("simple_container", EventTypes.CLICK),
        ("choice", EventTypes.CHANGE),
        ("record_selector", EventTypes.CHANGE),
        ("checkbox", EventTypes.CHANGE),
        ("rating_input", EventTypes.CHANGE),
    ],
)
def test_create_workflow_action(data_fixture, element_type, event):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_element(
        type(element_type_registry.get(element_type)), page=page
    )
    workflow_action_type = NotificationWorkflowActionType()
    workflow_action = (
        BuilderWorkflowActionService()
        .create_workflow_action(
            user, workflow_action_type, page=page, element=element, event=event
        )
        .specific
    )

    assert workflow_action is not None
    assert workflow_action.element is element
    assert BuilderWorkflowAction.objects.count() == 1


@pytest.mark.django_db
def test_create_workflow_action_no_permissions(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action_type = NotificationWorkflowActionType()

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().create_workflow_action(
            user, workflow_action_type, page=page, element=element, event=event
        )


@pytest.mark.django_db
def test_delete_workflow_action(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    assert BuilderWorkflowAction.objects.count() == 1

    BuilderWorkflowActionService().delete_workflow_action(user, workflow_action)

    assert BuilderWorkflowAction.objects.count() == 0


@pytest.mark.django_db
def test_delete_workflow_action_no_permissions(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().delete_workflow_action(user, workflow_action)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "element_type,event",
    [
        ("button", EventTypes.CLICK),
        ("choice", EventTypes.CHANGE),
        ("record_selector", EventTypes.CHANGE),
        ("checkbox", EventTypes.CHANGE),
        ("rating_input", EventTypes.CHANGE),
    ],
)
def test_update_workflow_action(data_fixture, element_type, event):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element_type_class = type(element_type_registry.get(element_type))
    element = data_fixture.create_builder_element(element_type_class, page=page)
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    element_changed = data_fixture.create_builder_element(element_type_class)

    workflow_action = (
        BuilderWorkflowActionService()
        .update_workflow_action(
            user, workflow_action, element=element_changed, event=event
        )
        .workflow_action
    )

    workflow_action.refresh_from_db()
    assert workflow_action.element_id == element_changed.id
    assert workflow_action.event == event


@pytest.mark.django_db
def test_update_workflow_action_change_type(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    updated_workflow_action = (
        BuilderWorkflowActionService()
        .update_workflow_action(
            user, workflow_action, type=CreateRowWorkflowActionType.type
        )
        .workflow_action
    )

    assert workflow_action.id != updated_workflow_action.id
    assert workflow_action.order == updated_workflow_action.order
    assert workflow_action.event == updated_workflow_action.event
    assert workflow_action.page_id == updated_workflow_action.page_id
    assert workflow_action.element_id == updated_workflow_action.element_id


@pytest.mark.django_db
def test_update_workflow_action_no_permissions(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    element_changed = data_fixture.create_builder_button_element()

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().update_workflow_action(
            user, workflow_action, element=element_changed
        )


@pytest.mark.django_db
def test_get_workflow_action(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    workflow_action_fetched = BuilderWorkflowActionService().get_workflow_action(
        user, workflow_action.id
    )

    assert workflow_action_fetched.id == workflow_action.id


@pytest.mark.django_db
def test_get_workflow_action_no_permissions(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().get_workflow_action(user, workflow_action.id)


@pytest.mark.django_db
def test_get_workflow_actions(data_fixture, stub_check_permissions):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action_one = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )
    workflow_action_two = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    def exclude_wa_1(
        actor,
        operation_name,
        queryset,
        workspace=None,
        context=None,
    ):
        return queryset.exclude(id=workflow_action_one.id)

    with stub_check_permissions() as stub:
        stub.filter_queryset = exclude_wa_1

        [
            workflow_action_two_fetched,
        ] = BuilderWorkflowActionService().get_workflow_actions(user, page)

        assert workflow_action_two_fetched.id == workflow_action_two.id


@pytest.mark.django_db
def test_get_builder_workflow_actions(data_fixture, stub_check_permissions):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    page2 = data_fixture.create_builder_page(builder=page.builder)

    element = data_fixture.create_builder_button_element(page=page)
    element2 = data_fixture.create_builder_button_element(page=page2)

    event = EventTypes.CLICK
    workflow_action_one = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )
    workflow_action_two = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )
    workflow_action_three = data_fixture.create_notification_workflow_action(
        page=page, element=element2, event=event
    )

    def exclude_wa_1(
        actor,
        operation_name,
        queryset,
        workspace=None,
        context=None,
    ):
        return queryset.exclude(id=workflow_action_one.id)

    with stub_check_permissions() as stub:
        stub.filter_queryset = exclude_wa_1

        was = BuilderWorkflowActionService().get_builder_workflow_actions(
            user, page.builder
        )

        assert sorted([w.id for w in was]) == sorted(
            [workflow_action_two.id, workflow_action_three.id]
        )


@pytest.mark.django_db
def test_get_workflow_actions_no_permissions(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    event = EventTypes.CLICK
    workflow_action_one = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )
    workflow_action_two = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=event
    )

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().get_workflow_actions(user, page)


@pytest.mark.django_db
def test_order_workflow_actions(data_fixture):
    user = data_fixture.create_user()
    element = data_fixture.create_builder_button_element(user=user)
    workflow_action_one = data_fixture.create_notification_workflow_action(
        element=element, order=0
    )
    workflow_action_two = data_fixture.create_notification_workflow_action(
        element=element,
        order=1,
    )

    BuilderWorkflowActionService().order_workflow_actions(
        user,
        element.page,
        [workflow_action_two.id, workflow_action_one.id],
        element=element,
    )

    workflow_action_one.refresh_from_db()
    workflow_action_two.refresh_from_db()

    assert workflow_action_one.order > workflow_action_two.order


@pytest.mark.django_db
def test_order_workflow_actions_user_not_in_workspace(data_fixture):
    user = data_fixture.create_user()
    element = data_fixture.create_builder_button_element()
    workflow_action_one = data_fixture.create_notification_workflow_action(
        element=element, order=0
    )
    workflow_action_two = data_fixture.create_notification_workflow_action(
        element=element, order=1
    )

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().order_workflow_actions(
            user,
            element.page,
            [workflow_action_two.id, workflow_action_one.id],
            element=element,
        )


@pytest.mark.django_db
def test_dispatch_action_with_incompatible_action(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=EventTypes.CLICK
    )
    dispatch_context = BuilderDispatchContext(HttpRequest(), page)
    with pytest.raises(BuilderWorkflowActionCannotBeDispatched):
        BuilderWorkflowActionService().dispatch_action(
            user, workflow_action, dispatch_context
        )


@pytest.mark.django_db
def test_dispatch_action_with_incompatible_action_checks_permissions_first(
    data_fixture,
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=EventTypes.CLICK
    )
    dispatch_context = BuilderDispatchContext(HttpRequest(), page)

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().dispatch_action(
            user, workflow_action, dispatch_context
        )

    with pytest.raises(PermissionDenied):
        BuilderWorkflowActionService().dispatch_action(
            AnonymousUser(), workflow_action, dispatch_context
        )


@pytest.mark.django_db
def test_dispatch_workflow_action_no_permissions(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page()
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, user=user
    )

    dispatch_context = BuilderDispatchContext(HttpRequest(), page)
    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().dispatch_action(
            user, workflow_action, dispatch_context
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "element_type,valid_event",
    [
        ("button", EventTypes.CLICK),
        ("heading", EventTypes.CLICK),
        ("text", EventTypes.CLICK),
        ("image", EventTypes.CLICK),
        ("column", EventTypes.CLICK),
        ("simple_container", EventTypes.CLICK),
        ("choice", EventTypes.CHANGE),
        ("record_selector", EventTypes.CHANGE),
        ("checkbox", EventTypes.CHANGE),
        ("rating_input", EventTypes.CHANGE),
    ],
)
def test_create_workflow_action_with_invalid_event(
    data_fixture, element_type, valid_event
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_element(
        type(element_type_registry.get(element_type)), page=page
    )
    workflow_action_type = NotificationWorkflowActionType()

    with pytest.raises(InvalidWorkflowActionEvent) as exc_info:
        BuilderWorkflowActionService().create_workflow_action(
            user, workflow_action_type, page=page, element=element, event="hover"
        )

    assert str(exc_info.value) == (
        f"The event 'hover' is not valid for the {element_type} element. "
        f"Valid events: {valid_event}."
    )
    assert BuilderWorkflowAction.objects.count() == 0


@pytest.mark.django_db
def test_create_workflow_action_with_dynamic_event(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    table = data_fixture.create_builder_table_element(
        page=page,
        fields=[{"name": "Button", "type": "button", "config": {"label": "'go'"}}],
    )
    button_field = table.fields.get(name="Button")
    workflow_action_type = NotificationWorkflowActionType()

    workflow_action = BuilderWorkflowActionService().create_workflow_action(
        user,
        workflow_action_type,
        page=page,
        element=table,
        event=f"{button_field.uid}_click",
    )
    assert workflow_action.event == f"{button_field.uid}_click"

    with pytest.raises(InvalidWorkflowActionEvent):
        BuilderWorkflowActionService().create_workflow_action(
            user,
            workflow_action_type,
            page=page,
            element=table,
            event=f"{uuid.uuid4()}_click",
        )


@pytest.mark.django_db
@pytest.mark.parametrize("event", [EventTypes.CLICK, EventTypes.CHANGE])
def test_create_workflow_action_without_element_only_accepts_static_events(
    data_fixture, event
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    workflow_action_type = NotificationWorkflowActionType()

    workflow_action = BuilderWorkflowActionService().create_workflow_action(
        user, workflow_action_type, page=page, event=event
    )
    assert workflow_action.element is None

    with pytest.raises(InvalidWorkflowActionEvent):
        BuilderWorkflowActionService().create_workflow_action(
            user, workflow_action_type, page=page, event="hover"
        )


@pytest.mark.django_db
@pytest.mark.parametrize(
    "element_type,valid_event",
    [
        ("button", EventTypes.CLICK),
        ("heading", EventTypes.CLICK),
        ("text", EventTypes.CLICK),
        ("image", EventTypes.CLICK),
        ("column", EventTypes.CLICK),
        ("simple_container", EventTypes.CLICK),
        ("choice", EventTypes.CHANGE),
        ("record_selector", EventTypes.CHANGE),
        ("checkbox", EventTypes.CHANGE),
        ("rating_input", EventTypes.CHANGE),
    ],
)
def test_update_workflow_action_with_invalid_event(
    data_fixture, element_type, valid_event
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    element = data_fixture.create_builder_element(
        type(element_type_registry.get(element_type)), page=page
    )
    workflow_action = data_fixture.create_notification_workflow_action(
        page=page, element=element, event=valid_event
    )

    with pytest.raises(InvalidWorkflowActionEvent):
        BuilderWorkflowActionService().update_workflow_action(
            user, workflow_action, event=EventTypes.SUBMIT
        )

    workflow_action.refresh_from_db()
    assert workflow_action.event == valid_event


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ["anonymous", "baserow_user"])
def test_dispatch_action_checks_element_visibility_whatever_the_managers_order(
    data_fixture, settings, actor
):
    """
    The visibility of the action's element is enforced by the service itself, so
    a hidden element's action can't be dispatched even when `element_visibility`
    runs after `allow_public_builder`, which allows any public dispatch.
    """

    managers = list(settings.PERMISSION_MANAGERS)
    managers.remove("element_visibility")
    managers.insert(managers.index("allow_public_builder") + 1, "element_visibility")
    settings.PERMISSION_MANAGERS = managers

    builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(
        builder=data_fixture.create_builder_application(), published_to=builder
    )
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_button_element(
        page=page, visibility=Element.VISIBILITY_TYPES.LOGGED_IN
    )
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK
    )

    user = AnonymousUser() if actor == "anonymous" else data_fixture.create_user()
    dispatch_context = BuilderDispatchContext(HttpRequest(), page)
    with pytest.raises(PermissionDenied):
        BuilderWorkflowActionService().dispatch_action(
            user, workflow_action, dispatch_context
        )


@pytest.mark.django_db
def test_dispatch_actor_of_a_baserow_account_on_a_published_builder(data_fixture):
    """
    A Baserow account has no role on a published builder, so it dispatches as a
    logged-out visitor. On the draft builder it keeps its own permissions, and a
    non-human account is never turned into a visitor.
    """

    user = data_fixture.create_user()
    draft = data_fixture.create_builder_application(user=user)
    published = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=published)
    identity = data_fixture.create_identity(workspace=draft.workspace)
    anonymous = AnonymousUser()
    service = BuilderWorkflowActionService()

    assert isinstance(service._get_dispatch_actor(user, published), AnonymousUser)
    assert service._get_dispatch_actor(user, draft) is user
    assert service._get_dispatch_actor(identity, published) is identity
    assert service._get_dispatch_actor(anonymous, published) is anonymous


@pytest.mark.django_db
def test_open_page_action_refuses_another_builders_page(data_fixture):
    from rest_framework.exceptions import ValidationError

    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    button = data_fixture.create_builder_button_element(page=page)
    elsewhere = data_fixture.create_builder_page(user=user)
    open_page = builder_workflow_action_type_registry.get("open_page")

    with pytest.raises(ValidationError):
        BuilderWorkflowActionService().create_workflow_action(
            user,
            open_page,
            page=page,
            element=button,
            event="click",
            navigation_type="page",
            navigate_to_page_id=elsewhere.id,
        )


@pytest.mark.django_db
def test_open_page_action_refuses_to_turn_on_another_builders_page(data_fixture):
    from rest_framework.exceptions import ValidationError

    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    button = data_fixture.create_builder_button_element(page=page)
    elsewhere = data_fixture.create_builder_page(user=user)
    workflow_action = BuilderWorkflowActionService().create_workflow_action(
        user,
        builder_workflow_action_type_registry.get("open_page"),
        page=page,
        element=button,
        event="click",
        navigation_type="custom",
        navigate_to_page_id=elsewhere.id,
    )

    with pytest.raises(ValidationError):
        BuilderWorkflowActionService().update_workflow_action(
            user, workflow_action, navigation_type="page"
        )
