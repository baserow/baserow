"""
Unit tests for the builder assistant tools.

Tests cover pages, data sources, elements, and workflow actions using
the RunContext + FunctionToolset pattern.
"""

from copy import deepcopy
from typing import Any
from uuid import uuid4

from django.db import connection
from django.test.utils import CaptureQueriesContext

import pytest
from pydantic import ValidationError
from pydantic_ai import ModelRetry

from baserow.contrib.builder.elements.models import (
    ButtonElement,
    HeadingElement,
    LinkElement,
    MenuElement,
    TableElement,
)
from baserow.contrib.builder.elements.operations import (
    ReadElementOperationType,
    UpdateElementOperationType,
)
from baserow.contrib.builder.pages.models import Page
from baserow.contrib.builder.tools.types import (
    ActionCreate,
    ButtonStyleOverride,
    CollectionElementCreate,
    DataSourceCreate,
    DataSourceItem,
    DataSourceSort,
    DataSourceUpdate,
    DisplayElementCreate,
    ElementItemCreate,
    ElementMove,
    ElementStyleUpdate,
    ElementUpdate,
    FormElementCreate,
    InputStyleOverride,
    LayoutElementCreate,
    LinkStyleOverride,
    MenuItemAdd,
    MenuItemCreate,
    PageCreate,
    PagePathParam,
    PageUpdate,
    TableColumnAdd,
    TableFieldConfig,
    TypographyStyleOverride,
)
from baserow.contrib.builder.tools.types.table_columns import (
    stored_formula_text,
)
from baserow.contrib.builder.workflow_actions.models import BuilderWorkflowAction
from baserow.contrib.builder.workflow_actions.operations import (
    CreateBuilderWorkflowActionOperationType,
)
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.core.action.handler import ActionHandler
from baserow.core.action.models import Action
from baserow.core.action.scopes import ApplicationActionScopeType
from baserow.core.exceptions import PermissionDenied
from baserow.core.formula.literals import (
    is_valid_formula,
    needs_formula,
    wrap_static_string,
)
from baserow.core.handler import CoreHandler
from baserow.core.integrations.models import Integration
from baserow.core.services.models import Service
from baserow.core.subjects import UserSubjectType
from baserow.core.tools.formula_utils import (
    ensure_valid_formula,
    formula_desc,
    formula_object,
    literal_or_placeholder,
)
from baserow.core.user_sources.models import UserSource
from baserow.test_utils.fixtures import Fixtures
from baserow_enterprise.assistant.tools.builder.agents import (
    repair_builder_formula_errors,
)
from baserow_enterprise.assistant.tools.builder.tools import (
    add_element_action_field_mapping,
    create_collection_elements,
    create_data_sources,
    create_display_elements,
    create_element_actions,
    create_form_elements,
    create_layout_elements,
    create_pages,
    list_data_sources,
    list_element_actions,
    list_elements,
    list_pages,
    move_elements,
    set_theme,
    setup_page,
    update_data_source,
    update_element,
    update_element_style,
    update_page,
)
from baserow_enterprise.assistant.tools.shared import ToolInputError
from baserow_enterprise.audit_log.models import AuditLogEntry
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role

from .utils import create_fake_tool_helpers, make_test_ctx


@pytest.fixture(autouse=True)
def mock_formula_generators(monkeypatch):
    """Mock all formula generation to avoid LLM requirement in tests."""

    def noop(*args, **kwargs):
        return []

    monkeypatch.setattr(
        "baserow_enterprise.assistant.tools.builder.agents.repair_builder_formula_errors",
        noop,
    )


# ===========================================================================
# Formula utils tests
# ===========================================================================


class TestFormulaUtils:
    def test_needs_formula_with_prefix(self):
        assert needs_formula("$formula: the product name")
        assert needs_formula("  $formula: upper case test  ")

    def test_needs_formula_with_raw_get(self):
        assert needs_formula("get('page_parameter.id')")
        assert needs_formula("concat('hello', ' ', get('user.name'))")

    def test_needs_formula_with_a_space_before_the_parenthesis(self):
        # The generator turns these near misses into formulas.
        assert needs_formula("get ('page_parameter.id')")
        assert needs_formula("concat ('a', 'b')")

    def test_needs_formula_with_raw_expressions(self):
        assert needs_formula("if(get('user.is_authenticated'), 'yes', 'no')")
        assert needs_formula("today()")
        assert needs_formula("now()")

    def test_needs_formula_with_literal(self):
        assert not needs_formula("Submit")
        assert not needs_formula("'Hello world'")
        assert not needs_formula(None)
        assert not needs_formula("")

    def test_formula_desc_strips_prefix(self):
        assert formula_desc("$formula: the product name") == "the product name"
        assert formula_desc("  $formula:  spaced  ") == "spaced"

    def test_needs_formula_with_inline_marker(self):
        assert needs_formula("New deal: $formula: the deal name")
        assert needs_formula("Name: $formula: the name\nEmail: $formula: the email")

    def test_formula_desc_keeps_static_text_around_inline_marker(self):
        desc = formula_desc("New deal: $formula: the deal name")
        assert "New deal: $formula: the deal name" in desc

    def test_literal_or_placeholder_inline_marker(self):
        assert literal_or_placeholder("New deal: $formula: the deal name") == "''"

    def test_formula_desc_passes_raw(self):
        assert formula_desc("get('page_parameter.id')") == "get('page_parameter.id')"

    def test_literal_or_placeholder_formula(self):
        assert literal_or_placeholder("$formula: something") == "''"
        assert literal_or_placeholder("get('field')") == "''"

    def test_literal_or_placeholder_literal(self):
        assert literal_or_placeholder("Submit") == "'Submit'"
        assert literal_or_placeholder(None) == "''"

    def test_wrap_static_string_escapes_apostrophes(self):
        assert wrap_static_string("Sales Managers' Week") == (
            "'Sales Managers\\' Week'"
        )
        assert wrap_static_string("Employees' Week") == "'Employees\\' Week'"

    def test_wrap_static_string_escapes_backslashes(self):
        assert wrap_static_string("C:\\") == "'C:\\\\'"

    def test_wrap_static_string_keeps_valid_literals(self):
        assert wrap_static_string("'Submit'") == "'Submit'"
        assert wrap_static_string("'It\\'s'") == "'It\\'s'"

    def test_wrap_static_string_rewraps_invalid_literals(self):
        # Looks quoted, but the inner apostrophe makes it invalid syntax.
        assert is_valid_formula(wrap_static_string("'Sales Managers' Week 3'"))

    @pytest.mark.parametrize(
        "value",
        [
            "Sales Managers' Week 3",
            "'Sales Managers' Week 3'",
            "Submit",
            "'Submit'",
            "C:\\",
            "",
        ],
    )
    def test_wrap_static_string_always_parses(self, value):
        assert is_valid_formula(wrap_static_string(value))

    def test_literal_or_placeholder_escapes_apostrophes(self):
        assert is_valid_formula(literal_or_placeholder("Sales Managers' Week 3"))

    def test_ensure_valid_formula_keeps_valid_formulas(self):
        assert ensure_valid_formula("get('page_parameter.id')") == (
            "get('page_parameter.id')"
        )
        assert ensure_valid_formula("'Submit'") == "'Submit'"
        assert ensure_valid_formula("") == ""

    def test_ensure_valid_formula_falls_back_to_a_literal(self):
        result = ensure_valid_formula("'Sales Managers' Week 3'")

        assert is_valid_formula(result)

    def test_formula_object_never_stores_an_invalid_formula(self):
        formula = formula_object("'Sales Managers' Week 3'")

        assert is_valid_formula(formula["formula"])


# ===========================================================================
# Page tools tests
# ===========================================================================


@pytest.mark.django_db
@pytest.mark.parametrize("has_page", [False, True])
def test_list_pages(data_fixture, has_page):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    if has_page:
        page = data_fixture.create_builder_page(
            builder=builder, name="Home", path="/home"
        )

    ctx = make_test_ctx(user, workspace)
    result = list_pages(ctx, application_id=builder.id, thought="test")

    assert len(result["pages"]) == int(has_page)
    if has_page:
        assert result["pages"][0]["name"] == "Home"
        assert result["pages"][0]["id"] == page.id
    assert result["application_id"] == builder.id
    assert "create_pages" in result["next_steps"]
    assert "existing page" in result["next_steps"]


@pytest.mark.django_db
def test_list_pages_shows_user_sources_only_to_who_may_list_them(
    data_fixture, monkeypatch
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    data_fixture.create_user_source_with_first_type(application=builder)
    ctx = make_test_ctx(user, workspace)

    assert len(list_pages(ctx, application_id=builder.id, thought="t")["user_sources"])

    check_permissions = CoreHandler.check_permissions

    def deny_listing_user_sources(self, actor, operation_name, *args, **kwargs):
        if operation_name == "application.list_user_sources":
            raise PermissionDenied()
        return check_permissions(self, actor, operation_name, *args, **kwargs)

    monkeypatch.setattr(CoreHandler, "check_permissions", deny_listing_user_sources)
    result = list_pages(ctx, application_id=builder.id, thought="t")

    assert result["user_sources"] == []
    assert result["available_roles"] == []


@pytest.mark.django_db(transaction=True)
def test_create_pages(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)

    ctx = make_test_ctx(user, workspace)
    result = create_pages(
        ctx,
        application_id=builder.id,
        pages=[
            PageCreate(name="Home", path="/"),
            PageCreate(
                name="Product Detail",
                path="/products/:id",
                path_params=[PagePathParam(name="id", type="numeric")],
            ),
        ],
        thought="test",
    )

    assert len(result["created_pages"]) == 2
    assert result["created_pages"][0]["name"] == "Home"
    assert result["created_pages"][1]["name"] == "Product Detail"
    assert result["created_pages"][1]["path"] == "/products/:id"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "parameters", [None, [PagePathParam(name="id", type="numeric")]]
)
def test_create_page_derives_omitted_path_parameters(data_fixture, parameters):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    request = {"name": "Edit", "path": "/edit/:id"}
    if parameters is not None:
        request["path_params"] = parameters
    result = create_pages(
        make_test_ctx(user, workspace),
        application_id=builder.id,
        pages=[PageCreate(**request)],
        thought="Create the editing page",
    )
    page = result["created_pages"][0]
    assert page["path_params"] == [
        {"name": "id", "type": "text" if parameters is None else "numeric"}
    ]


def test_create_page_lists_path_parameters_in_path_order():
    page = PageCreate(
        name="Edit",
        path="/edit/:id/:slug",
        path_params=[PagePathParam(name="slug", type="numeric")],
    )

    assert [param.name for param in page.path_params] == ["id", "slug"]


@pytest.mark.parametrize(
    "path, parameters",
    [("/edit/:id/:id", []), ("/edit/:id", [PagePathParam(name="other")])],
)
def test_create_page_still_rejects_inconsistent_path_parameters(path, parameters):
    with pytest.raises(ValidationError, match="Path parameters must match"):
        PageCreate(name="Edit", path=path, path_params=parameters)


@pytest.mark.django_db(transaction=True)
def test_create_pages_skips_duplicates(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = create_pages(
        ctx,
        application_id=builder.id,
        pages=[
            PageCreate(name="Home", path="/"),
            PageCreate(name="About", path="/about"),
        ],
        thought="test",
    )

    assert len(result["created_pages"]) == 1
    assert result["created_pages"][0]["name"] == "About"
    assert len(result["existing_pages"]) == 1


# ===========================================================================
# Empty payload guard tests
# ===========================================================================


@pytest.mark.django_db
@pytest.mark.parametrize(
    "tool,kwargs,arg_name",
    [
        (create_pages, {"application_id": 1, "pages": []}, "pages"),
        (create_data_sources, {"page_id": 1, "data_sources": []}, "data_sources"),
        (create_display_elements, {"page_id": 1, "elements": []}, "elements"),
        (create_layout_elements, {"page_id": 1, "elements": []}, "elements"),
        (create_form_elements, {"page_id": 1, "elements": []}, "elements"),
        (create_collection_elements, {"page_id": 1, "elements": []}, "elements"),
        (create_element_actions, {"page_id": 1, "actions": []}, "actions"),
    ],
)
def test_create_tools_reject_an_empty_payload(data_fixture, tool, kwargs, arg_name):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)

    with pytest.raises(ModelRetry, match=f"empty `{arg_name}`"):
        tool(make_test_ctx(user, workspace), thought="test", **kwargs)


@pytest.mark.django_db
def test_setup_page_rejects_an_empty_payload(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)

    with pytest.raises(ModelRetry, match="no content"):
        setup_page(make_test_ctx(user, workspace), page_id=1, thought="test")


# ===========================================================================
# Data source tools tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_create_list_rows_data_source(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    field = data_fixture.create_text_field(table=table, name="Name")

    ctx = make_test_ctx(user, workspace)
    result = create_data_sources(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="products_ds",
                name="Products",
                type="list_rows",
                table_id=table.id,
                sortings=[DataSourceSort(field_id=field.id)],
            ),
        ],
        thought="test",
    )

    assert len(result["created_data_sources"]) == 1
    assert result["created_data_sources"][0]["name"] == "Products"
    assert result["created_data_sources"][0]["type"] == "list_rows"
    assert "products_ds" in result["ref_to_id_map"]


@pytest.mark.django_db(transaction=True)
def test_create_get_row_data_source(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(
        builder=builder, name="Detail", path="/detail/:id"
    )
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)

    ctx = make_test_ctx(user, workspace)
    result = create_data_sources(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="product_ds",
                name="Product",
                type="get_row",
                table_id=table.id,
                row_id="1",
            ),
        ],
        thought="test",
    )

    assert len(result["created_data_sources"]) == 1
    assert result["created_data_sources"][0]["type"] == "get_row"


@pytest.mark.django_db
def test_list_data_sources(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = list_data_sources(ctx, page_id=page.id, thought="test")

    assert result["data_sources"] == []


def test_a_get_row_data_source_may_leave_out_its_row_id():
    """Without a row_id, a get_row reads the first row its view selects."""

    data_source = DataSourceCreate(ref="ds", name="Test", type="get_row", table_id=1)

    assert data_source.row_id is None


@pytest.mark.parametrize("row_id", [None, "", "  "])
def test_update_row_action_requires_a_row_id(row_id):
    with pytest.raises(ValueError, match="Missing: row_id"):
        ActionCreate(
            type="update_row",
            element="btn",
            table_id=1,
            row_id=row_id,
            field_values=[],
        )


# ===========================================================================
# Element tools tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_create_heading_element(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Welcome", level=1),
        ],
        thought="test",
    )

    assert len(result["created_elements"]) == 1
    assert result["created_elements"][0]["type"] == "heading"
    assert result["created_elements"][0]["ref"] == "h1"


@pytest.mark.django_db(transaction=True)
def test_created_elements_are_reported_when_formula_update_is_denied(
    data_fixture, enterprise_data_fixture, enable_enterprise, synced_roles, monkeypatch
):
    owner = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=owner)
    builder = data_fixture.create_builder_application(user=owner, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    user = enterprise_data_fixture.create_user()
    enterprise_data_fixture.create_user_workspace(
        user=user, workspace=workspace, permissions="NO_ACCESS"
    )
    role = Role.objects.create(
        name="Create elements without updates", workspace=workspace
    )
    role.operations.set(
        Role.objects.get(uid="BUILDER").operations.exclude(
            name=UpdateElementOperationType.type
        )
    )
    RoleAssignmentHandler._init = False
    RoleAssignmentHandler().assign_role(
        user, workspace, role=role, scope=builder.application_ptr
    )
    monkeypatch.setattr(
        "baserow_enterprise.assistant.tools.builder.agents.get_formula_generator",
        lambda *args: lambda *args: {"value": "'Welcome'"},
    )
    monkeypatch.setattr(
        "baserow_enterprise.assistant.tools.builder.agents.repair_builder_formula_errors",
        repair_builder_formula_errors,
    )

    result = create_display_elements(
        make_test_ctx(user, workspace),
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="heading", type="heading", value="$formula: the welcome text"
            )
        ],
        thought="Create the heading",
    )

    element = HeadingElement.objects.get(page=page)
    assert [item["id"] for item in result["created_elements"]] == [element.id]
    assert element.value["formula"] != "'Welcome'"
    assert result["errors"] == [
        "Permission denied while configuring element 'heading'. "
        "The element was created, but its formulas were not applied. "
        "Do not retry the denied operation."
    ]


@pytest.mark.django_db
def test_formula_update_denial_preserves_previous_value(
    data_fixture, enterprise_data_fixture, enable_enterprise, synced_roles, monkeypatch
):
    owner = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=owner)
    builder = data_fixture.create_builder_application(user=owner, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    element = data_fixture.create_builder_heading_element(
        page=page, value=formula_object("'Original'")
    )
    user = enterprise_data_fixture.create_user()
    enterprise_data_fixture.create_user_workspace(
        user=user, workspace=workspace, permissions="NO_ACCESS"
    )
    role = Role.objects.create(
        name="Read elements without updates", workspace=workspace
    )
    role.operations.set(
        Role.objects.get(uid="BUILDER").operations.exclude(
            name=UpdateElementOperationType.type
        )
    )
    RoleAssignmentHandler._init = False
    RoleAssignmentHandler().assign_role(
        user,
        workspace,
        role=Role.objects.get(uid="BUILDER"),
        scope=builder.application_ptr,
    )

    def generate_after_losing_update_permission(*args: Any) -> dict[str, str]:
        RoleAssignmentHandler().assign_role(
            user, workspace, role=role, scope=builder.application_ptr
        )
        return {"value": "'Changed'"}

    monkeypatch.setattr(
        "baserow_enterprise.assistant.tools.builder.agents.get_formula_generator",
        lambda *args: generate_after_losing_update_permission,
    )
    monkeypatch.setattr(
        "baserow_enterprise.assistant.tools.builder.agents.repair_builder_formula_errors",
        repair_builder_formula_errors,
    )

    result = update_element(
        make_test_ctx(user, workspace),
        page_id=page.id,
        element=ElementUpdate(
            element_id=element.id, value="$formula: a changed heading"
        ),
        thought="Update the heading.",
    )
    element.refresh_from_db()
    assert element.value["formula"] == "'Original'"
    assert result["status"] == "error"
    assert result["updated_fields"] == []
    assert result["errors"] == [
        "Permission denied while applying element formulas. "
        "Previous formula values were retained. Do not retry the denied operation."
    ]


@pytest.mark.django_db(transaction=True)
def test_setup_page_reports_elements_when_action_phase_is_denied(
    data_fixture, enterprise_data_fixture, enable_enterprise, synced_roles
):
    owner = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=owner)
    builder = data_fixture.create_builder_application(user=owner, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    user = enterprise_data_fixture.create_user()
    enterprise_data_fixture.create_user_workspace(
        user=user, workspace=workspace, permissions="NO_ACCESS"
    )
    role = Role.objects.create(
        name="Create elements without actions", workspace=workspace
    )
    role.operations.set(
        Role.objects.get(uid="BUILDER").operations.exclude(
            name=CreateBuilderWorkflowActionOperationType.type
        )
    )
    RoleAssignmentHandler._init = False
    RoleAssignmentHandler().assign_role(
        user, workspace, role=role, scope=builder.application_ptr
    )
    ctx = make_test_ctx(user, workspace)

    result = setup_page(
        ctx,
        page_id=page.id,
        data_sources=[],
        elements=[ElementItemCreate(ref="button", type="button", value="Notify")],
        actions=[ActionCreate(type="notification", element="button", title="Done")],
        thought="Set up the notification page",
    )

    element = ButtonElement.objects.get(page=page)
    assert [item["id"] for item in result["created_elements"]] == [element.id]
    assert not BuilderWorkflowAction.objects.filter(page=page).exists()
    assert result["error"] == "setup_page stopped because permission was denied."
    assert "Earlier changes may have been applied" in result["next_steps"]


@pytest.mark.django_db(transaction=True)
def test_create_elements_propagates_permission_denied(data_fixture, monkeypatch):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    def deny(*args, **kwargs):
        raise PermissionDenied()

    monkeypatch.setattr("baserow.contrib.builder.tools.helpers.create_element", deny)

    with pytest.raises(PermissionDenied):
        create_display_elements(
            make_test_ctx(user, workspace),
            page_id=page.id,
            elements=[
                DisplayElementCreate(ref="h1", type="heading", value="Welcome", level=1)
            ],
            thought="test",
        )


@pytest.mark.django_db(transaction=True)
def test_assistant_created_element_is_undoable(data_fixture):
    # The assistant runs its element mutations through the undoable action types,
    # registered under the user's session + a per-message action group (set on the
    # user by the assistant view). This lets the client undo them with the standard
    # session-scoped undo. Regression for "No more actions to undo" after the
    # assistant created an element.
    import uuid as uuid_module

    from django.db import transaction

    from baserow.api.sessions import set_client_undo_redo_action_group_id
    from baserow.contrib.builder.action_scopes import PageActionScopeType
    from baserow.contrib.builder.elements.models import Element
    from baserow.core.action.handler import ActionHandler

    session_id = str(uuid_module.uuid4())
    user = data_fixture.create_user(session_id=session_id)
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    # Mirror the assistant view: a per-message action group on the acting user.
    set_client_undo_redo_action_group_id(user, str(uuid_module.uuid4()))

    ctx = make_test_ctx(user, workspace)
    create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Welcome", level=1),
        ],
        thought="test",
    )

    element = Element.objects.get(page=page)

    # The undo view runs inside a transaction (ActionHandler uses select_for_update).
    with transaction.atomic():
        ActionHandler.undo(user, [PageActionScopeType.value(page.id)], session_id)

    # The element created by the assistant is gone after undo.
    assert not Element.objects.filter(id=element.id).exists()


@pytest.mark.django_db(transaction=True)
def test_create_column_with_children(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    # Create column layout first
    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)
    layout_result = create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(ref="cols", type="column", column_amount=2),
        ],
        thought="test",
    )

    assert len(layout_result["created_elements"]) == 1
    assert layout_result["created_elements"][0]["type"] == "column"

    # Then add children using display elements
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="left_heading",
                type="heading",
                value="Left",
                parent_element="cols",
                place_in_container="0",
            ),
            DisplayElementCreate(
                ref="right_heading",
                type="heading",
                value="Right",
                parent_element="cols",
                place_in_container="1",
            ),
        ],
        thought="test",
    )

    assert len(result["created_elements"]) == 2
    assert result["created_elements"][0]["type"] == "heading"
    assert result["created_elements"][1]["type"] == "heading"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "element_type", ["simple_container", "column", "repeat", "form_container"]
)
def test_empty_container_response_directs_requested_content_completion(
    data_fixture, element_type
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    ctx = make_test_ctx(user, workspace)
    if element_type == "repeat":
        source = data_fixture.create_builder_local_baserow_list_rows_data_source(
            page=page
        )
        tool = create_collection_elements
        element = CollectionElementCreate(
            ref="container", type=element_type, data_source=source.id
        )
    elif element_type == "form_container":
        tool = create_form_elements
        element = FormElementCreate(ref="container", type=element_type)
    else:
        tool = create_layout_elements
        element = LayoutElementCreate(ref="container", type=element_type)

    result = tool(ctx, page_id=page.id, elements=[element], thought="Add the layout.")
    assert result["empty_containers"] == result["created_elements"]
    assert "requested content" in result["next_steps"]
    assert "parent_element" in result["next_steps"]
    assert "current_record" in result["next_steps"]
    if element_type == "form_container":
        assert "create_element_actions" in result["next_steps"]
        assert "submit" in result["next_steps"]


@pytest.mark.django_db
def test_empty_container_response_uses_actual_children_created_in_same_batch(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    result = create_layout_elements(
        make_test_ctx(user, workspace),
        page_id=page.id,
        elements=[
            LayoutElementCreate(ref="outer", type="simple_container"),
            LayoutElementCreate(
                ref="inner", type="simple_container", parent_element="outer"
            ),
        ],
        thought="Group the requested content.",
    )
    assert result["empty_containers"] == [result["created_elements"][1]]


@pytest.mark.django_db
def test_empty_container_response_identifies_ids_when_refs_repeat(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    result = create_layout_elements(
        make_test_ctx(user, workspace),
        page_id=page.id,
        elements=[
            LayoutElementCreate(ref="card", type="simple_container"),
            LayoutElementCreate(ref="card", type="simple_container"),
            LayoutElementCreate(
                ref="child", type="simple_container", parent_element="card"
            ),
        ],
        thought="Create the requested groups.",
    )
    assert result["empty_containers"] == [
        result["created_elements"][0],
        result["created_elements"][2],
    ]


@pytest.mark.django_db
def test_empty_container_response_excludes_failed_creation(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    result = create_layout_elements(
        make_test_ctx(user, workspace),
        page_id=page.id,
        elements=[
            LayoutElementCreate(
                ref="card", type="simple_container", parent_element="missing"
            )
        ],
        thought="Add the requested content container.",
    )
    assert not result["created_elements"]
    assert result["errors"]
    assert "empty_containers" not in result
    assert "next_steps" not in result


@pytest.mark.django_db(transaction=True)
def test_create_form_container_with_inputs(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")

    ctx = make_test_ctx(user, workspace)
    result = create_form_elements(
        ctx,
        page_id=page.id,
        elements=[
            FormElementCreate(
                ref="form",
                type="form_container",
                submit_button_label="Submit",
            ),
            FormElementCreate(
                ref="name_input",
                type="input_text",
                label="Name",
                placeholder="Enter your name",
                required=True,
                parent_element="form",
            ),
            FormElementCreate(
                ref="email_input",
                type="input_text",
                label="Email",
                validation_type="email",
                required=True,
                parent_element="form",
            ),
        ],
        thought="test",
    )

    assert len(result["created_elements"]) == 3
    assert result["created_elements"][0]["type"] == "form_container"
    assert result["created_elements"][1]["type"] == "input_text"
    assert result["created_elements"][2]["type"] == "input_text"
    assert "empty_containers" not in result
    assert "create_element_actions" in result["next_steps"]


@pytest.mark.django_db
def test_list_elements(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = list_elements(ctx, page_id=page.id, thought="test")

    assert result["elements"] == []


@pytest.mark.django_db
def test_list_elements_shows_table_columns(data_fixture: Fixtures) -> None:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    table_element = data_fixture.create_builder_table_element(
        page=page,
        fields=[
            {
                "name": "Name",
                "type": "text",
                "config": {"value": "get('current_record.field_1')"},
            },
            {"name": "Price", "type": "text", "config": {"value": "'42 USD'"}},
            {"name": "Empty", "type": "text", "config": {"value": ""}},
            {"name": "Go", "type": "button", "config": {"label": "'Go'"}},
            {
                "name": "Site",
                "type": "link",
                "config": {"navigate_to_url": "'https://baserow.io'"},
            },
            {
                "name": "Stars",
                "type": "rating",
                "config": {"value": "get('current_record.field_2')", "max_value": 5},
            },
            {
                "name": "Done",
                "type": "boolean",
                "config": {"value": "get('current_record.field_3')"},
            },
        ],
    )
    uids = [
        str(uid)
        for uid in table_element.fields.order_by("order").values_list("uid", flat=True)
    ]

    result = list_elements(
        make_test_ctx(user, workspace), page_id=page.id, thought="test"
    )

    table = next(el for el in result["elements"] if el["id"] == table_element.id)
    assert table["table_columns"] == [
        {
            "uid": uids[0],
            "name": "Name",
            "type": "text",
            "value": "get('current_record.field_1')",
        },
        {"uid": uids[1], "name": "Price", "type": "text", "value": "'42 USD'"},
        {"uid": uids[2], "name": "Empty", "type": "text", "value": ""},
        {"uid": uids[3], "name": "Go", "type": "button", "label": "'Go'"},
        {"uid": uids[4], "name": "Site", "type": "link"},
        {
            "uid": uids[5],
            "name": "Stars",
            "type": "rating",
            "value": "get('current_record.field_2')",
        },
        {
            "uid": uids[6],
            "name": "Done",
            "type": "boolean",
            "value": "get('current_record.field_3')",
        },
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("config", [{"value": None}, {}], ids=["null", "missing"])
def test_list_elements_reads_columns_without_a_formula(
    data_fixture: Fixtures, config: dict[str, Any]
) -> None:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    table_element = data_fixture.create_builder_table_element(
        page=page, fields=[{"name": "Name", "type": "text", "config": config}]
    )
    uid = str(table_element.fields.get().uid)

    result = list_elements(
        make_test_ctx(user, workspace), page_id=page.id, thought="test"
    )

    table = next(el for el in result["elements"] if el["id"] == table_element.id)
    assert table["table_columns"] == [
        {"uid": uid, "name": "Name", "type": "text", "value": ""}
    ]


@pytest.mark.django_db
def test_list_elements_orders_table_columns_by_position(data_fixture: Fixtures) -> None:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    table_element = data_fixture.create_builder_table_element(
        page=page,
        fields=[
            {"name": name, "type": "text", "config": {"value": ""}}
            for name in ("First", "Second", "Third")
        ],
    )
    table_element.fields.filter(name="First").update(order=5)

    result = list_elements(
        make_test_ctx(user, workspace), page_id=page.id, thought="test"
    )

    table = next(el for el in result["elements"] if el["id"] == table_element.id)
    assert [column["name"] for column in table["table_columns"]] == [
        "Second",
        "Third",
        "First",
    ]


@pytest.mark.django_db
def test_list_elements_leaves_table_columns_out_for_other_elements(
    data_fixture: Fixtures,
) -> None:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    heading = data_fixture.create_builder_heading_element(page=page, value="'Title'")

    result = list_elements(
        make_test_ctx(user, workspace), page_id=page.id, thought="test"
    )

    [element] = result["elements"]
    assert element["id"] == heading.id
    assert "table_columns" not in element


@pytest.mark.django_db
def test_list_elements_shows_a_table_without_columns(data_fixture: Fixtures) -> None:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    table_element = data_fixture.create_builder_table_element(page=page, fields=[])

    result = list_elements(
        make_test_ctx(user, workspace), page_id=page.id, thought="test"
    )

    [table] = result["elements"]
    assert (table["id"], table["table_columns"]) == (table_element.id, [])


@pytest.mark.django_db
def test_list_elements_shows_the_data_source_a_table_reads(
    data_fixture: Fixtures,
) -> None:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page
    )
    reading = data_fixture.create_builder_table_element(
        page=page, data_source=data_source
    )
    unbound = data_fixture.create_builder_table_element(page=page, data_source=None)

    result = list_elements(
        make_test_ctx(user, workspace), page_id=page.id, thought="test"
    )

    tables = {element["id"]: element for element in result["elements"]}
    assert tables[reading.id]["data_source_id"] == data_source.id
    assert "data_source_id" not in tables[unbound.id]


@pytest.mark.parametrize(
    "config,key,expected",
    [
        pytest.param(
            {"value": {"formula": "get('a')", "mode": "advanced", "version": "0.1"}},
            "value",
            "get('a')",
            id="formula-object",
        ),
        pytest.param({"value": "get('a')"}, "value", "get('a')", id="plain-string"),
        pytest.param({"label": {"formula": "'Go'"}}, "label", "'Go'", id="label-key"),
        pytest.param({"label": {"formula": "'Go'"}}, "value", "", id="other-key"),
        pytest.param({"value": {"formula": None}}, "value", "", id="null-formula"),
        pytest.param({"value": {}}, "value", "", id="empty-object"),
        pytest.param({"value": None}, "value", "", id="null-value"),
        pytest.param({"value": 5}, "value", "", id="number"),
        pytest.param({}, "value", "", id="empty-config"),
        pytest.param(None, "value", "", id="null-config"),
        pytest.param("get('a')", "value", "", id="string-config"),
    ],
)
def test_stored_formula_text_reads_what_a_column_holds(
    config: Any, key: str, expected: str
) -> None:
    assert stored_formula_text(config, key) == expected


@pytest.mark.django_db
def test_list_elements_reads_table_columns_without_extra_queries(
    data_fixture: Fixtures,
) -> None:
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    columns = [
        {"name": f"Column {index}", "type": "text", "config": {"value": "'x'"}}
        for index in range(3)
    ]
    # Both pages hold four elements of the same two types, so only the tables differ.
    many_tables = data_fixture.create_builder_page(builder=builder)
    for _ in range(3):
        data_fixture.create_builder_table_element(
            page=many_tables, fields=deepcopy(columns)
        )
    data_fixture.create_builder_heading_element(page=many_tables, value="'Title'")
    one_table = data_fixture.create_builder_page(builder=builder)
    data_fixture.create_builder_table_element(page=one_table, fields=deepcopy(columns))
    for _ in range(3):
        data_fixture.create_builder_heading_element(page=one_table, value="'Title'")
    ctx = make_test_ctx(user, workspace)

    def count_queries(page: Page) -> int:
        # A cold first call runs extra queries that fill the caches.
        list_elements(ctx, page_id=page.id, thought="test")
        with CaptureQueriesContext(connection) as captured:
            list_elements(ctx, page_id=page.id, thought="test")
        return len(captured)

    assert count_queries(many_tables) == count_queries(one_table)


@pytest.mark.django_db(transaction=True)
def test_create_text_and_button(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="txt", type="text", value="Hello world"),
            DisplayElementCreate(ref="btn", type="button", value="Click me"),
        ],
        thought="test",
    )

    assert len(result["created_elements"]) == 2
    assert result["created_elements"][0]["type"] == "text"
    assert result["created_elements"][1]["type"] == "button"


@pytest.mark.django_db(transaction=True)
def test_create_image_element(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="img",
                type="image",
                image_url="https://example.com/img.png",
                alt_text="Example",
            ),
        ],
        thought="test",
    )

    assert len(result["created_elements"]) == 1
    assert result["created_elements"][0]["type"] == "image"


# ===========================================================================
# Workflow action tools tests
# ===========================================================================


def _table_button_action_context(data_fixture, column_names):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    database = data_fixture.create_database_application(
        user=user, workspace=page.builder.workspace
    )
    table = data_fixture.create_database_table(user=user, database=database)
    source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, table=table
    )
    element = data_fixture.create_builder_table_element(
        user=user,
        page=page,
        data_source=source,
        fields=[
            {"name": name, "type": "button", "config": {"label": f"'{name}'"}}
            for name in column_names
        ],
    )
    ctx = make_test_ctx(user, page.builder.workspace)
    return ctx, page, element


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("events", [("click", "click"), ("Open_click", "Remove_click")])
def test_table_button_actions_do_not_guess_view_or_delete(data_fixture, events):
    ctx, page, element = _table_button_action_context(data_fixture, ["View", "Delete"])
    detail_page = data_fixture.create_builder_page(builder=page.builder)
    table = element.data_source.service.specific.table
    service_count = Service.objects.count()

    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="open_page",
                element=element.id,
                event=events[0],
                navigate_to_page_id=detail_page.id,
            ),
            ActionCreate(
                type="delete_row",
                element=element.id,
                event=events[1],
                table_id=table.id,
                row_id="get('current_record.id')",
            ),
        ],
        thought="Create separate View and Delete row buttons.",
    )

    assert result["created_actions"] == []
    assert len(result["errors"]) == 2
    assert all(
        "View_click" in error and "Delete_click" in error for error in result["errors"]
    )
    assert not BuilderWorkflowAction.objects.filter(element=element).exists()
    assert Service.objects.count() == service_count


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("use_uid", [False, True])
def test_table_button_actions_attach_to_distinct_columns(
    data_fixture, monkeypatch, use_uid
):
    monkeypatch.setattr(
        "baserow_enterprise.assistant.tools.builder.agents.repair_builder_formula_errors",
        repair_builder_formula_errors,
    )
    monkeypatch.setattr(
        "baserow_enterprise.assistant.tools.builder.agents.get_formula_generator",
        lambda *args: lambda formulas, context: formulas,
    )
    ctx, page, element = _table_button_action_context(data_fixture, ["View", "Delete"])
    view_field, delete_field = list(element.fields.order_by("order"))
    detail_page = data_fixture.create_builder_page(
        builder=page.builder,
        path="/detail/:id",
        path_params=[{"name": "id", "type": "numeric"}],
    )
    table = element.data_source.service.specific.table

    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="open_page",
                element=element.id,
                event=f"{view_field.uid}_click" if use_uid else "view_click",
                navigate_to_page_id=detail_page.id,
                page_parameters=[{"name": "id", "value": "get('current_record.id')"}],
            ),
            ActionCreate(
                type="delete_row",
                element=element.id,
                event=f"{delete_field.uid}_click" if use_uid else "Delete_click",
                table_id=table.id,
                row_id="get('current_record.id')",
            ),
        ],
        thought="Create separate View and Delete row buttons.",
    )

    assert "errors" not in result
    assert len(result["created_actions"]) == 2
    saved_actions = {
        action.event: action.get_type().type
        for action in BuilderWorkflowAction.objects.filter(element=element)
    }
    assert saved_actions == {
        f"{view_field.uid}_click": "open_page",
        f"{delete_field.uid}_click": "delete_row",
    }
    view_action = BuilderWorkflowAction.objects.get(
        element=element, event=f"{view_field.uid}_click"
    ).specific
    delete_action = BuilderWorkflowAction.objects.get(
        element=element, event=f"{delete_field.uid}_click"
    ).specific
    assert (
        view_action.page_parameters[0]["value"]["formula"] == "get('current_record.id')"
    )
    assert (
        delete_action.service.specific.row_id["formula"] == "get('current_record.id')"
    )


@pytest.mark.django_db(transaction=True)
def test_setup_page_keeps_valid_table_button_action_when_another_is_ambiguous(
    data_fixture,
):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    detail_page = data_fixture.create_builder_page(builder=page.builder)
    database = data_fixture.create_database_application(
        user=user, workspace=page.builder.workspace
    )
    table = data_fixture.create_database_table(user=user, database=database)
    ctx = make_test_ctx(user, page.builder.workspace)

    result = setup_page(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="items", name="Items", type="list_rows", table_id=table.id
            )
        ],
        elements=[
            ElementItemCreate(
                ref="table",
                type="table",
                data_source="items",
                fields=[
                    TableFieldConfig(name="View", type="button", label="View"),
                    TableFieldConfig(name="Delete", type="button", label="Delete"),
                ],
            )
        ],
        actions=[
            ActionCreate(
                type="open_page",
                element="table",
                event="View_click",
                navigate_to_page_id=detail_page.id,
            ),
            ActionCreate(
                type="delete_row",
                element="table",
                table_id=table.id,
                row_id="get('current_record.id')",
            ),
        ],
        thought="Create row buttons without guessing their actions.",
    )

    assert len(result["created_data_sources"]) == 1
    assert len(result["created_elements"]) == 1
    assert len(result["created_actions"]) == 1
    assert len(result["errors"]) == 1
    assert "delete_row" in result["errors"][0]
    element_id = result["created_elements"][0]["id"]
    action = BuilderWorkflowAction.objects.get(element_id=element_id)
    assert action.get_type().type == "open_page"
    assert (
        action.event == f"{action.element.specific.fields.get(name='View').uid}_click"
    )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "column_names,event",
    [
        (["View"], "click"),
        (["View"], "Unknown_click"),
        (["View"], "submit"),
        (["View"], "00000000-0000-0000-0000-000000000000_click"),
        (["View", " view "], "View_click"),
    ],
)
def test_table_button_action_requires_an_unambiguous_valid_event(
    data_fixture, column_names, event
):
    ctx, page, element = _table_button_action_context(data_fixture, column_names)
    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="notification", element=element.id, event=event, title="'Done'"
            )
        ],
        thought="Attach a row button action.",
    )

    actions = BuilderWorkflowAction.objects.filter(element=element)
    if event == "click":
        assert "errors" not in result
        assert actions.get().event == f"{element.fields.get().uid}_click"
    else:
        assert result["created_actions"] == []
        assert len(result["errors"]) == 1
        assert not actions.exists()
        assert all(
            str(field.uid) in result["errors"][0] for field in element.fields.all()
        )


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("same_builder", [True, False])
def test_table_button_action_cannot_target_an_element_on_another_page(
    data_fixture, same_builder
):
    ctx, page, element = _table_button_action_context(data_fixture, ["View", "Delete"])
    other_page = data_fixture.create_builder_page(
        builder=page.builder if same_builder else None
    )
    protected_element = data_fixture.create_builder_table_element(
        page=other_page,
        fields=[
            {"name": "Private action", "type": "button", "config": {"label": "'Go'"}},
            {
                "name": "Private delete",
                "type": "button",
                "config": {"label": "'Delete'"},
            },
        ],
    )
    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="notification", element=protected_element.id, title="'Hi'"
            )
        ],
        thought="Attach a row button action.",
    )

    assert result["created_actions"] == []
    assert len(result["errors"]) == 1
    assert "Private" not in result["errors"][0]
    assert all(
        str(field.uid) not in result["errors"][0]
        for field in protected_element.fields.all()
    )
    assert not BuilderWorkflowAction.objects.filter(element=protected_element).exists()


@pytest.mark.django_db(transaction=True)
def test_table_button_action_checks_read_access_before_event_errors(
    data_fixture, monkeypatch
):
    ctx, page, element = _table_button_action_context(data_fixture, ["View", "Delete"])
    original_check = CoreHandler.check_permissions

    def deny_element_read(self, actor, operation_name, *args, **kwargs):
        if operation_name == ReadElementOperationType.type:
            raise PermissionDenied()
        return original_check(self, actor, operation_name, *args, **kwargs)

    monkeypatch.setattr(CoreHandler, "check_permissions", deny_element_read)

    with pytest.raises(PermissionDenied):
        create_element_actions(
            ctx,
            page_id=page.id,
            actions=[
                ActionCreate(type="notification", element=element.id, title="'Hi'")
            ],
            thought="Attach a row button action.",
        )
    assert not BuilderWorkflowAction.objects.filter(element=element).exists()


@pytest.mark.django_db(transaction=True)
def test_create_action_still_accepts_shared_elements_of_the_same_builder(data_fixture):
    user = data_fixture.create_user()
    page = data_fixture.create_builder_page(user=user)
    button = data_fixture.create_builder_button_element(
        user=user, page=page.builder.shared_page
    )
    result = create_element_actions(
        make_test_ctx(user, page.builder.workspace),
        page_id=page.id,
        actions=[ActionCreate(type="notification", element=button.id, title="'Hi'")],
        thought="Attach an action to a shared button.",
    )

    assert "errors" not in result
    assert len(result["created_actions"]) == 1
    assert BuilderWorkflowAction.objects.get(element=button).event == "click"


@pytest.mark.django_db(transaction=True)
def test_create_notification_action(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    # Create a button to attach the action to
    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)
    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="btn", type="button", value="Notify"),
        ],
        thought="test",
    )
    assert len(el_result["created_elements"]) == 1

    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="notification",
                element="btn",
                title="'Success!'",
                description="'Item was created.'",
            ),
        ],
        thought="test",
    )

    assert len(result["created_actions"]) == 1
    assert result["created_actions"][0]["type"] == "notification"


@pytest.mark.django_db(transaction=True)
def test_create_open_page_action(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    target_page = data_fixture.create_builder_page(
        builder=builder, name="Detail", path="/detail"
    )

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)
    create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="link", type="button", value="Go"),
        ],
        thought="test",
    )

    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="open_page",
                element="link",
                navigate_to_page_id=target_page.id,
            ),
        ],
        thought="test",
    )

    assert len(result["created_actions"]) == 1
    assert result["created_actions"][0]["type"] == "open_page"


@pytest.mark.django_db(transaction=True)
def test_create_open_page_action_without_its_parameters_returns_to_the_model(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    target_page = data_fixture.create_builder_page(
        builder=builder,
        name="Detail",
        path="/detail/:id",
        path_params=[{"name": "id", "type": "numeric"}],
    )

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)
    create_display_elements(
        ctx,
        page_id=page.id,
        elements=[DisplayElementCreate(ref="link", type="button", value="Go")],
        thought="test",
    )

    refused = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="open_page", element="link", navigate_to_page_id=target_page.id
            ),
            ActionCreate(type="notification", element="link", title="Hi"),
        ],
        thought="test",
    )

    assert [item["type"] for item in refused["created_actions"]] == ["notification"]
    assert "missing: id" in refused["errors"][0]
    assert "Give page_parameters" in refused["errors"][0]
    assert not BuilderWorkflowAction.objects.filter(
        openpageworkflowaction__isnull=False
    ).exists()

    retried = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="open_page",
                element="link",
                navigate_to_page_id=target_page.id,
                page_parameters=[{"name": "id", "value": "'1'"}],
            ),
        ],
        thought="test",
    )

    assert "errors" not in retried
    assert retried["created_actions"][0]["type"] == "open_page"


@pytest.mark.django_db(transaction=True)
def test_setup_page_open_page_without_its_parameters_returns_to_the_model(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    target_page = data_fixture.create_builder_page(
        builder=builder,
        name="Detail",
        path="/detail/:id",
        path_params=[{"name": "id", "type": "numeric"}],
    )

    result = setup_page(
        make_test_ctx(user, workspace, create_fake_tool_helpers()),
        page_id=page.id,
        elements=[ElementItemCreate(ref="go", type="button", value="Go")],
        actions=[
            ActionCreate(
                type="open_page", element="go", navigate_to_page_id=target_page.id
            ),
        ],
        thought="test",
    )

    assert len(result["created_elements"]) == 1
    assert "created_actions" not in result
    assert "missing: id" in result["errors"][0]


def test_open_page_action_extracts_page_param_formulas():
    """open_page actions with $formula: page parameters should produce formulas."""

    from baserow.contrib.builder.tools.types.workflow_action import (
        ParameterMapping,
    )

    action = ActionCreate(
        type="open_page",
        element="btn",
        navigate_to_page_id=99,
        page_parameters=[
            ParameterMapping(name="id", value="$formula: the row id"),
        ],
    )
    formulas = action.get_formulas_to_create(None, None)
    assert "page_param_0" in formulas
    assert "row id" in formulas["page_param_0"]


def test_open_page_action_no_formulas_for_static():
    """open_page actions without $formula: should produce no formulas."""

    from baserow.contrib.builder.tools.types.workflow_action import (
        ParameterMapping,
    )

    action = ActionCreate(
        type="open_page",
        element="btn",
        navigate_to_page_id=99,
        page_parameters=[
            ParameterMapping(name="id", value="42"),
        ],
    )
    formulas = action.get_formulas_to_create(None, None)
    assert formulas == {}


@pytest.mark.parametrize("page_id", [0, -7])
def test_action_create_rejects_a_non_positive_id(page_id):
    with pytest.raises(ValueError, match="never a valid ID"):
        ActionCreate(type="open_page", element="btn", navigate_to_page_id=page_id)


def test_action_create_names_the_missing_required_fields():
    with pytest.raises(ValueError, match="Missing: table_id, row_id"):
        ActionCreate(type="delete_row", element="btn")


@pytest.mark.django_db(transaction=True)
def test_create_row_action(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    field = data_fixture.create_text_field(table=table, name="Name")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # Create form with submit button
    create_form_elements(
        ctx,
        page_id=page.id,
        elements=[
            FormElementCreate(ref="form", type="form_container"),
        ],
        thought="test",
    )

    from baserow.contrib.builder.tools.types import FieldValueMapping

    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="create_row",
                element="form",
                event="submit",
                table_id=table.id,
                field_values=[
                    FieldValueMapping(field_id=str(field.id), value="'test value'"),
                ],
            ),
        ],
        thought="test",
    )

    assert len(result["created_actions"]) == 1
    assert result["created_actions"][0]["type"] == "create_row"
    assert result["created_actions"][0]["event"] == "submit"


@pytest.mark.django_db
def test_list_actions(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = list_element_actions(ctx, page_id=page.id, thought="test")

    assert result["workflow_actions"] == []


# ===========================================================================
# add_element_action_field_mapping tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_add_action_field_mapping_creates_mapping(data_fixture):
    """add_element_action_field_mapping should create a field mapping on an existing action."""

    from baserow_enterprise.assistant.tools.builder.tools import (
        add_element_action_field_mapping,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    email_field = data_fixture.create_text_field(table=table, name="Email")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # Create a form and create_row action with one field mapping
    from baserow.contrib.builder.tools.types import FieldValueMapping

    form = create_form_elements(
        ctx,
        page_id=page.id,
        elements=[
            FormElementCreate(ref="form", type="form_container"),
            FormElementCreate(ref="input", type="input_text", parent_element="form"),
        ],
        thought="test",
    )
    input_id = form["ref_to_id_map"]["input"]
    action_result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="create_row",
                element="form",
                event="submit",
                table_id=table.id,
                field_values=[
                    FieldValueMapping(field_id=str(name_field.id), value="'Alice'"),
                ],
            ),
        ],
        thought="test",
    )
    action_id = action_result["created_actions"][0]["id"]

    # Now add a second field mapping via add_element_action_field_mapping
    result = add_element_action_field_mapping(
        ctx,
        action_id=action_id,
        field_id=email_field.id,
        value_formula=f"get('form_data.{input_id}')",
        thought="test",
    )

    assert result["status"] == "created"
    mappings = result["updated_action"]["field_mappings"]
    assert len(mappings) == 2
    mapped_field_ids = {m["field_id"] for m in mappings}
    assert name_field.id in mapped_field_ids
    assert email_field.id in mapped_field_ids


@pytest.mark.django_db(transaction=True)
def test_add_action_field_mapping_updates_existing(data_fixture):
    """add_element_action_field_mapping should update an existing field mapping."""

    from baserow_enterprise.assistant.tools.builder.tools import (
        add_element_action_field_mapping,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    from baserow.contrib.builder.tools.types import FieldValueMapping

    form = create_form_elements(
        ctx,
        page_id=page.id,
        elements=[
            FormElementCreate(ref="form", type="form_container"),
            FormElementCreate(ref="input", type="input_text", parent_element="form"),
        ],
        thought="test",
    )
    input_id = form["ref_to_id_map"]["input"]
    action_result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="create_row",
                element="form",
                event="submit",
                table_id=table.id,
                field_values=[
                    FieldValueMapping(field_id=str(name_field.id), value="'Alice'"),
                ],
            ),
        ],
        thought="test",
    )
    action_id = action_result["created_actions"][0]["id"]

    # Update the existing mapping with a new formula
    result = add_element_action_field_mapping(
        ctx,
        action_id=action_id,
        field_id=name_field.id,
        value_formula=f"get('form_data.{input_id}')",
        thought="test",
    )

    assert result["status"] == "updated"
    mappings = result["updated_action"]["field_mappings"]
    assert [m["field_id"] for m in mappings] == [name_field.id]


@pytest.mark.django_db
def test_add_action_field_mapping_goes_through_the_action_type(data_fixture):
    from baserow.contrib.builder.workflow_actions.actions import (
        UpdateBuilderWorkflowActionActionType,
    )
    from baserow.core.action.models import Action
    from baserow_enterprise.assistant.tools.builder.tools import (
        add_element_action_field_mapping,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    email_field = data_fixture.create_text_field(table=table, name="Email")
    ctx = make_test_ctx(user, workspace)
    action = _create_row_action_on_form(ctx, page, table, name_field)

    result = add_element_action_field_mapping(
        ctx,
        action_id=action.id,
        field_id=email_field.id,
        value_formula="'a@b.c'",
        thought="test",
    )

    assert result["status"] == "created"
    mappings = result["updated_action"]["field_mappings"]
    assert sorted(m["field_id"] for m in mappings) == sorted(
        [name_field.id, email_field.id]
    )
    assert Action.objects.filter(
        type=UpdateBuilderWorkflowActionActionType.type
    ).exists()


@pytest.mark.django_db(transaction=True)
def test_add_action_field_mapping_failure_keeps_the_mappings(data_fixture, monkeypatch):
    from baserow.contrib.integrations.local_baserow.models import (
        LocalBaserowTableServiceFieldMapping,
    )
    from baserow_enterprise.assistant.tools.builder.tools import (
        add_element_action_field_mapping,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    email_field = data_fixture.create_text_field(table=table, name="Email")
    ctx = make_test_ctx(user, workspace)
    action = _create_row_action_on_form(ctx, page, table, name_field)

    def fail(*args, **kwargs):
        raise RuntimeError("lock timeout")

    monkeypatch.setattr(
        LocalBaserowTableServiceFieldMapping.objects, "bulk_create", fail
    )
    with pytest.raises(RuntimeError):
        add_element_action_field_mapping(
            ctx,
            action_id=action.id,
            field_id=email_field.id,
            value_formula="'a@b.c'",
            thought="test",
        )

    assert list(
        LocalBaserowTableServiceFieldMapping.objects.filter(
            service_id=action.service_id
        ).values_list("field_id", flat=True)
    ) == [name_field.id]


@pytest.mark.django_db
def test_add_action_field_mapping_locks_the_service_before_reading(data_fixture):
    from baserow_enterprise.assistant.tools.builder.tools import (
        add_element_action_field_mapping,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    email_field = data_fixture.create_text_field(table=table, name="Email")
    ctx = make_test_ctx(user, workspace)
    action = _create_row_action_on_form(ctx, page, table, name_field)

    with CaptureQueriesContext(connection) as queries:
        add_element_action_field_mapping(
            ctx,
            action_id=action.id,
            field_id=email_field.id,
            value_formula="'a@b.c'",
            thought="test",
        )

    sqls = [q["sql"] for q in queries.captured_queries]
    lock = next(
        i
        for i, sql in enumerate(sqls)
        if "FOR UPDATE" in sql and '"core_service"' in sql
    )
    read = next(
        i
        for i, sql in enumerate(sqls)
        if sql.startswith("SELECT") and "localbaserowtableservicefieldmapping" in sql
    )
    assert lock < read


@pytest.mark.django_db
@pytest.mark.parametrize(
    "value_formula",
    ["get('form_data.999999')", "get('page_parameter.nope')", "$formula: the name"],
)
def test_add_action_field_mapping_refuses_a_value_the_page_cant_read(
    data_fixture, value_formula
):
    from baserow_enterprise.assistant.tools.builder.tools import (
        add_element_action_field_mapping,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    email_field = data_fixture.create_text_field(table=table, name="Email")
    ctx = make_test_ctx(user, workspace)
    action = _create_row_action_on_form(ctx, page, table, name_field)

    with pytest.raises(ToolInputError):
        add_element_action_field_mapping(
            ctx,
            action_id=action.id,
            field_id=email_field.id,
            value_formula=value_formula,
            thought="test",
        )

    mappings = action.service.specific.field_mappings.all()
    assert [m.field_id for m in mappings] == [name_field.id]


def _create_row_action_on_form(ctx, page, table, field) -> BuilderWorkflowAction:
    from baserow.contrib.builder.tools.types import FieldValueMapping

    create_form_elements(
        ctx,
        page_id=page.id,
        elements=[FormElementCreate(ref="form", type="form_container")],
        thought="test",
    )
    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="create_row",
                element="form",
                event="submit",
                table_id=table.id,
                field_values=[FieldValueMapping(field_id=str(field.id), value="'A'")],
            ),
        ],
        thought="test",
    )
    action_id = result["created_actions"][0]["id"]
    return BuilderWorkflowAction.objects.get(id=action_id).specific


@pytest.mark.django_db(transaction=True)
def test_add_action_field_mapping_requires_update_permission(
    data_fixture, enterprise_data_fixture, enable_enterprise, synced_roles
):
    owner = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=owner)
    builder = data_fixture.create_builder_application(user=owner, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=owner, workspace=workspace)
    table = data_fixture.create_database_table(user=owner, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    email_field = data_fixture.create_text_field(table=table, name="Email")
    action = _create_row_action_on_form(
        make_test_ctx(owner, workspace), page, table, name_field
    )
    viewer = enterprise_data_fixture.create_user()
    enterprise_data_fixture.create_user_workspace(
        user=viewer, workspace=workspace, permissions="NO_ACCESS"
    )
    RoleAssignmentHandler._init = False
    RoleAssignmentHandler().assign_role(
        viewer, workspace, role=Role.objects.get(uid="VIEWER")
    )

    with pytest.raises(PermissionDenied):
        add_element_action_field_mapping(
            make_test_ctx(viewer, workspace),
            action_id=action.id,
            field_id=email_field.id,
            value_formula="'B'",
            thought="test",
        )

    mappings = action.service.specific.field_mappings.all()
    assert [m.field_id for m in mappings] == [name_field.id]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("same_workspace", [True, False])
def test_add_action_field_mapping_rejects_fields_outside_the_action_table(
    data_fixture, same_workspace
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    other_table = (
        data_fixture.create_database_table(database=database)
        if same_workspace
        else data_fixture.create_database_table()
    )
    other_field = data_fixture.create_text_field(table=other_table, name="Salary")
    ctx = make_test_ctx(user, workspace)
    action = _create_row_action_on_form(ctx, page, table, name_field)

    with pytest.raises(ToolInputError) as exc_info:
        add_element_action_field_mapping(
            ctx,
            action_id=action.id,
            field_id=other_field.id,
            value_formula="'B'",
            thought="test",
        )

    assert "Salary" not in str(exc_info.value)
    mappings = action.service.specific.field_mappings.all()
    assert [m.field_id for m in mappings] == [name_field.id]


@pytest.mark.django_db(transaction=True)
def test_add_action_field_mapping_updates_mapping_of_trashed_field(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    ctx = make_test_ctx(user, workspace)
    action = _create_row_action_on_form(ctx, page, table, name_field)
    FieldHandler().delete_field(user, name_field)

    result = add_element_action_field_mapping(
        ctx,
        action_id=action.id,
        field_id=name_field.id,
        value_formula="'B'",
        thought="test",
    )

    assert result["status"] == "updated"


@pytest.mark.django_db(transaction=True)
def test_add_action_field_mapping_rejects_action_without_table(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    button = data_fixture.create_builder_button_element(page=page)
    action = data_fixture.create_local_baserow_create_row_workflow_action(
        user=user, page=page, element=button, event="click"
    )

    with pytest.raises(ToolInputError, match="has no table selected"):
        add_element_action_field_mapping(
            make_test_ctx(user, workspace),
            action_id=action.id,
            field_id=name_field.id,
            value_formula="'B'",
            thought="test",
        )

    assert not action.service.specific.field_mappings.exists()


# ===========================================================================
# Element ref tracking tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_element_ref_tracking_across_calls(data_fixture):
    """Verify that element refs created in one call are available in the next."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # First call: create a button
    create_display_elements(
        ctx,
        page_id=page.id,
        elements=[DisplayElementCreate(ref="btn", type="button", value="Click")],
        thought="test",
    )

    # Second call: create an action referencing the button from the first call
    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(type="notification", element="btn", title="'Hello'"),
        ],
        thought="test",
    )

    assert len(result["created_actions"]) == 1


# ===========================================================================
# Theme tests
# ===========================================================================


@pytest.mark.django_db
def test_set_theme(data_fixture, monkeypatch):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    ctx = make_test_ctx(user, workspace)

    applied = {}

    def fake_apply_theme(builder_instance, theme_name, user=None):
        applied["builder"] = builder_instance
        applied["theme"] = theme_name
        applied["user"] = user
        return True

    monkeypatch.setattr(
        "baserow.contrib.builder.tools.themes.apply_theme",
        fake_apply_theme,
    )

    result = set_theme(
        ctx,
        application_id=builder.id,
        theme_name="eclipse",
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["application_id"] == builder.id
    assert result["theme"] == "eclipse"
    assert applied["theme"] == "eclipse"
    assert applied["builder"].id == builder.id


@pytest.mark.django_db
def test_apply_theme_function(data_fixture):
    """apply_theme should update theme properties on an existing builder."""

    from baserow.contrib.builder.tools.themes import apply_theme

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)

    # Before: default color
    original_color = builder.colorthemeconfigblock.primary_color

    applied = apply_theme(builder, "lavender", user)
    assert applied is not None

    builder.colorthemeconfigblock.refresh_from_db()
    assert builder.colorthemeconfigblock.primary_color != original_color


# ===========================================================================
# Element update tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_update_heading_value(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # Create a heading first
    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Old Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    # Update the heading value
    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(element_id=element_id, value="New Title"),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["element_id"] == element_id
    assert result["element_type"] == "heading"
    assert "value" in result["updated_fields"]

    # Verify the update persisted
    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    assert el.specific.value["formula"] == "'New Title'"


@pytest.mark.django_db(transaction=True)
def test_update_input_text_label(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_form_elements(
        ctx,
        page_id=page.id,
        elements=[
            FormElementCreate(
                ref="name_input",
                type="input_text",
                label="Old Label",
                required=False,
            ),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(element_id=element_id, label="New Label", required=True),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["element_type"] == "input_text"
    assert "label" in result["updated_fields"]
    assert "required" in result["updated_fields"]

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id).specific
    assert el.label["formula"] == "'New Label'"
    assert el.required is True


@pytest.mark.django_db(transaction=True)
def test_update_column_amount(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(ref="cols", type="column", column_amount=2),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(element_id=element_id, column_amount=3),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["element_type"] == "column"
    assert "column_amount" in result["updated_fields"]

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id).specific
    assert el.column_amount == 3


@pytest.mark.django_db(transaction=True)
def test_update_ignores_irrelevant_fields(data_fixture):
    """An unsupported field must not be acknowledged as a successful update."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    with pytest.raises(ToolInputError, match="column_amount"):
        update_element(
            ctx,
            page_id=page.id,
            element=ElementUpdate(
                element_id=element_id, value="Updated Title", column_amount=3
            ),
            thought="test",
        )

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id).specific
    assert el.value["formula"] == "'Title'"


@pytest.mark.django_db
def test_button_navigation_requires_a_saved_click_action(data_fixture):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    page = data_fixture.create_builder_page(builder=builder)
    target = data_fixture.create_builder_page(builder=builder)
    ctx = make_test_ctx(user, builder.workspace)

    invalid = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="cta",
                type="button",
                value="Go",
                navigation_type="custom",
                navigate_to_url="/contact",
            )
        ],
        thought="Add navigation.",
    )
    assert invalid["created_elements"] == []
    assert "open_page action" in invalid["errors"][0]
    assert not ButtonElement.objects.filter(page=page).exists()

    created = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[DisplayElementCreate(ref="cta", type="button", value="Go")],
        thought="Create the button before its action.",
    )
    button_id = created["created_elements"][0]["id"]
    with pytest.raises(ToolInputError, match="open_page action"):
        update_element(
            ctx,
            page_id=page.id,
            element=ElementUpdate(
                element_id=button_id,
                navigation_type="page",
                navigate_to_page_id=target.id,
            ),
            thought="Configure navigation.",
        )
    assert not BuilderWorkflowAction.objects.filter(element_id=button_id).exists()

    result = create_element_actions(
        ctx,
        page_id=page.id,
        actions=[
            ActionCreate(
                type="open_page",
                element=button_id,
                event="click",
                navigate_to_page_id=target.id,
            )
        ],
        thought="Attach the button's click navigation.",
    )
    action = BuilderWorkflowAction.objects.get(
        id=result["created_actions"][0]["id"]
    ).specific
    assert action.element_id == button_id
    assert action.event == "click"
    assert action.navigate_to_page_id == target.id


@pytest.mark.django_db(transaction=True)
def test_update_with_formula_prefix(data_fixture):
    """Verify $formula: triggers placeholder + formula generation."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Static"),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    # The formula prefix should cause a placeholder to be set initially
    el_update = ElementUpdate(element_id=element_id, value="$formula: the product name")

    # Check that to_update_kwargs uses placeholder for formula values
    kwargs = el_update.to_update_kwargs("heading")
    assert kwargs["value"]["formula"] == "''"

    # Check that get_formulas_to_update returns the formula description
    formulas = el_update.get_formulas_to_update(None, None, "heading")
    assert "value" in formulas
    assert "product name" in formulas["value"]


def test_update_datetime_picker_formula_detected():
    """datetime_picker with $formula: default_value should trigger formula generation."""

    el_update = ElementUpdate(
        element_id=1, default_value="$formula: get('current_record.field_1439')"
    )

    # to_update_kwargs should set a placeholder for datetime_picker
    kwargs = el_update.to_update_kwargs("datetime_picker")
    assert "default_value" in kwargs
    assert kwargs["default_value"]["formula"] == "''"

    # get_formulas_to_update should detect the formula for datetime_picker
    formulas = el_update.get_formulas_to_update(None, None, "datetime_picker")
    assert "default_value" in formulas


def test_update_duration_input_formula_detected():
    """duration_input with $formula: default_value should trigger formula generation."""

    el_update = ElementUpdate(
        element_id=1, default_value="$formula: get('current_record.field_1439')"
    )

    # to_update_kwargs should set a placeholder for duration_input
    kwargs = el_update.to_update_kwargs("duration_input")
    assert "default_value" in kwargs
    assert kwargs["default_value"]["formula"] == "''"

    # get_formulas_to_update should detect the formula for duration_input
    formulas = el_update.get_formulas_to_update(None, None, "duration_input")
    assert "default_value" in formulas


# ===========================================================================
# Page update tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_update_page_name(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = update_page(
        ctx,
        page=PageUpdate(page_id=page.id, name="Dashboard"),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["page"]["name"] == "Dashboard"
    assert result["page"]["path"] == "/home"
    assert "name" in result["updated_fields"]
    assert "path" not in result["updated_fields"]


@pytest.mark.django_db(transaction=True)
def test_update_page_path_and_params(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(
        builder=builder, name="Detail", path="/detail"
    )

    ctx = make_test_ctx(user, workspace)
    result = update_page(
        ctx,
        page=PageUpdate(
            page_id=page.id,
            path="/detail/:id",
            path_params=[PagePathParam(name="id", type="numeric")],
        ),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["page"]["path"] == "/detail/:id"
    assert len(result["page"]["path_params"]) == 1
    assert result["page"]["path_params"][0]["name"] == "id"
    assert "path" in result["updated_fields"]
    assert "path_params" in result["updated_fields"]


@pytest.mark.django_db(transaction=True)
def test_update_page_visibility(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    ctx = make_test_ctx(user, workspace)
    result = update_page(
        ctx,
        page=PageUpdate(page_id=page.id, visibility="logged-in"),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["page"]["visibility"] == "logged-in"
    assert "visibility" in result["updated_fields"]


# ===========================================================================
# Data source update tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_update_data_source_name(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # Create a data source first
    ds_result = create_data_sources(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="ds1", name="Old Name", type="list_rows", table_id=table.id
            ),
        ],
        thought="test",
    )
    ds_id = ds_result["created_data_sources"][0]["id"]

    result = update_data_source(
        ctx,
        page_id=page.id,
        data_source=DataSourceUpdate(data_source_id=ds_id, name="New Name"),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["data_source_id"] == ds_id
    assert "name" in result["updated_fields"]

    from baserow.contrib.builder.data_sources.handler import DataSourceHandler

    ds = DataSourceHandler().get_data_source(ds_id)
    assert ds.name == "New Name"


@pytest.mark.django_db(transaction=True)
def test_update_data_source_table(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table1 = data_fixture.create_database_table(user=user, database=database)
    table2 = data_fixture.create_database_table(user=user, database=database)

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    ds_result = create_data_sources(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="ds1", name="Products", type="list_rows", table_id=table1.id
            ),
        ],
        thought="test",
    )
    ds_id = ds_result["created_data_sources"][0]["id"]

    result = update_data_source(
        ctx,
        page_id=page.id,
        data_source=DataSourceUpdate(data_source_id=ds_id, table_id=table2.id),
        thought="test",
    )

    assert result["status"] == "ok"
    assert "table_id" in result["updated_fields"]

    from baserow.contrib.builder.data_sources.handler import DataSourceHandler

    ds = DataSourceHandler().get_data_source(ds_id)
    assert ds.service.specific.table_id == table2.id


def test_update_data_source_formula_detected():
    """$formula: row_id should trigger formula generation."""

    ds_update = DataSourceUpdate(
        data_source_id=1, row_id="$formula: the id from the page parameter"
    )

    formulas = ds_update.get_formulas_to_update(None, None)
    assert "row_id" in formulas
    assert "page parameter" in formulas["row_id"]


def test_update_data_source_search_query_formula():
    """$formula: search_query should trigger formula generation."""

    ds_update = DataSourceUpdate(
        data_source_id=1, search_query="$formula: the search input text"
    )

    formulas = ds_update.get_formulas_to_update(None, None)
    assert "search_query" in formulas


# ---------------------------------------------------------------------------
# Shared element tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_create_menu_with_items(data_fixture):
    """Creating a menu element with menu_items should produce MenuItemElement rows."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/")
    page2 = data_fixture.create_builder_page(
        builder=builder, name="About", path="/about"
    )

    ctx = make_test_ctx(user, workspace)
    result = create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(
                ref="hdr",
                type="header",
            ),
            LayoutElementCreate(
                ref="nav",
                type="menu",
                parent_element="hdr",
                menu_items=[
                    MenuItemCreate(name="Home", page_id=page.id),
                    MenuItemCreate(name="About", page_id=page2.id),
                ],
            ),
        ],
        thought="test",
    )

    assert len(result["created_elements"]) == 2

    # Menu should be on the shared page (child of header)
    from baserow.contrib.builder.elements.handler import ElementHandler

    menu_id = result["ref_to_id_map"]["nav"]
    menu_el = ElementHandler().get_element(menu_id).specific
    assert menu_el.page.shared, "Menu should be on the shared page"

    items = list(menu_el.menu_items.all().order_by("menu_item_order"))
    assert len(items) == 2
    assert items[0].name == "Home"
    assert items[0].navigate_to_page_id == page.id
    assert items[1].name == "About"
    assert items[1].navigate_to_page_id == page2.id


@pytest.mark.django_db(transaction=True)
def test_update_menu_items(data_fixture):
    """update_element with add_menu_items adds links after the existing items."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/")
    page2 = data_fixture.create_builder_page(
        builder=builder, name="About", path="/about"
    )
    page3 = data_fixture.create_builder_page(
        builder=builder, name="Contact", path="/contact"
    )

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # Create header + menu with 1 item
    result = create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(ref="hdr", type="header"),
            LayoutElementCreate(
                ref="nav",
                type="menu",
                parent_element="hdr",
                menu_items=[MenuItemCreate(name="Home", page_id=page.id)],
            ),
        ],
        thought="test",
    )
    menu_id = result["ref_to_id_map"]["nav"]
    assert "empty_containers" not in result
    menu_el = MenuElement.objects.get(id=menu_id)
    home_uid = menu_el.menu_items.get().uid

    # Update to 3 items
    update_result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=menu_id,
            add_menu_items=[
                MenuItemAdd(name="About", page_id=page2.id),
                MenuItemAdd(name="Contact", page_id=page3.id),
            ],
        ),
        thought="test",
    )

    assert update_result["status"] == "ok"
    assert update_result["updated_fields"] == ["add_menu_items"]

    items = list(menu_el.menu_items.all().order_by("menu_item_order"))
    assert len(items) == 3
    assert items[0].name == "Home"
    assert items[0].uid == home_uid
    assert items[1].name == "About"
    assert items[1].navigate_to_page_id == page2.id
    assert items[2].name == "Contact"
    assert items[2].navigate_to_page_id == page3.id


@pytest.mark.django_db
@pytest.mark.parametrize("element_type", ["header", "footer"])
def test_update_shared_container_clears_menu_items(data_fixture, element_type):
    user = data_fixture.create_user()
    builder = data_fixture.create_builder_application(user=user)
    page = data_fixture.create_builder_page(builder=builder)
    ctx = make_test_ctx(user, builder.workspace)
    created = create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(
                ref="container",
                type=element_type,
                menu_items=[MenuItemCreate(name="Home", page_id=page.id)],
            )
        ],
        thought="Create shared navigation.",
    )
    element_id = created["created_elements"][0]["id"]
    menu = MenuElement.objects.get(page__builder=builder)
    assert menu.parent_element_id == element_id
    assert menu.menu_items.count() == 1
    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=element_id,
            remove_menu_items=[str(menu.menu_items.get().uid)],
        ),
        thought="Clear the navigation items.",
    )
    assert result["updated_fields"] == ["remove_menu_items"]
    assert result["menu_items"] == []
    assert not menu.menu_items.exists()


# ===========================================================================
# Element style tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_update_element_style_box_model(data_fixture):
    """Set border, padding, margin, background, width — all sides uniform."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            border_color="#ff0000",
            border_size=2,
            padding=30,
            margin=10,
            border_radius=8,
            background="color",
            background_color="#00ff00",
            width="full",
        ),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["element_type"] == "heading"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    for side in ("top", "bottom", "left", "right"):
        assert getattr(el, f"style_border_{side}_color") == "#ff0000"
        assert getattr(el, f"style_border_{side}_size") == 2
        assert getattr(el, f"style_padding_{side}") == 30
        assert getattr(el, f"style_margin_{side}") == 10
    assert el.style_border_radius == 8
    assert el.style_background == "color"
    assert el.style_background_color == "#00ff00"
    assert el.style_width == "full"


@pytest.mark.django_db(transaction=True)
def test_update_element_style_reset(data_fixture):
    """Apply custom styles, then reset to defaults."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    # Apply custom styles
    update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            padding=50,
            border_size=5,
            background="color",
            background_color="#123456",
        ),
        thought="test",
    )

    # Reset
    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(element_id=element_id, reset=True),
        thought="test",
    )

    assert result["status"] == "ok"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    assert el.style_padding_top == 10
    assert el.style_padding_left == 20
    assert el.style_border_top_size == 0
    assert el.style_background == "none"
    assert el.style_background_color == "#ffffffff"


@pytest.mark.django_db
def test_update_element_style_reset_uses_the_model_defaults(data_fixture):
    from baserow.contrib.builder.elements.models import Element

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    heading = data_fixture.create_builder_heading_element(page=page)
    Element.objects.filter(id=heading.id).update(style_width_child="small")
    ctx = make_test_ctx(user, workspace)

    update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(element_id=heading.id, reset=True),
        thought="test",
    )

    heading.refresh_from_db()
    default = Element._meta.get_field("style_width_child").get_default()
    assert heading.style_width_child == default


@pytest.mark.django_db(transaction=True)
def test_update_element_style_reset_with_overrides(data_fixture):
    """reset=True + padding=50 → padding=50 all sides, rest at defaults."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(element_id=element_id, reset=True, padding=50),
        thought="test",
    )

    assert result["status"] == "ok"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    for side in ("top", "bottom", "left", "right"):
        assert getattr(el, f"style_padding_{side}") == 50
    # Other fields at defaults
    assert el.style_border_top_size == 0
    assert el.style_background == "none"


@pytest.mark.django_db(transaction=True)
def test_update_element_style_partial(data_fixture):
    """Only set background_color — other fields untouched."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    from baserow.contrib.builder.elements.handler import ElementHandler

    el_before = ElementHandler().get_element(element_id)
    padding_before = el_before.style_padding_top

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            background_color="#abcdef",
        ),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["updated_fields"] == ["style_background_color"]

    el = ElementHandler().get_element(element_id)
    assert el.style_background_color == "#abcdef"
    assert el.style_padding_top == padding_before  # unchanged


@pytest.mark.django_db(transaction=True)
def test_update_element_style_button_overrides(data_fixture):
    """Button element with button style overrides → styles JSON."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="btn", type="button", value="Click me"),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            button=ButtonStyleOverride(
                background_color="#ff0000",
                text_color="#ffffff",
            ),
        ),
        thought="test",
    )

    assert result["status"] == "ok"
    assert result["element_type"] == "button"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    styles = el.styles
    assert styles["button"]["button_background_color"] == "#ff0000"
    assert styles["button"]["button_text_color"] == "#ffffff"


@pytest.mark.django_db(transaction=True)
def test_update_element_style_typography_overrides(data_fixture):
    """Heading element with typography overrides → styles JSON."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            typography=TypographyStyleOverride(
                heading_1_text_color="#333333",
                heading_1_font_size=32,
                heading_1_text_alignment="center",
            ),
        ),
        thought="test",
    )

    assert result["status"] == "ok"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    styles = el.styles
    assert styles["typography"]["heading_1_text_color"] == "#333333"
    assert styles["typography"]["heading_1_font_size"] == 32
    assert styles["typography"]["heading_1_text_alignment"] == "center"


@pytest.mark.django_db(transaction=True)
def test_update_element_style_input_overrides(data_fixture):
    """Input text element with input overrides → styles JSON."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Form", path="/form")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_form_elements(
        ctx,
        page_id=page.id,
        elements=[
            FormElementCreate(ref="inp", type="input_text", label="Name"),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            input=InputStyleOverride(
                input_background_color="#f0f0f0",
                input_border_color="#cccccc",
                label_text_color="#666666",
            ),
        ),
        thought="test",
    )

    assert result["status"] == "ok"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    styles = el.styles
    assert styles["input"]["input_background_color"] == "#f0f0f0"
    assert styles["input"]["input_border_color"] == "#cccccc"
    assert styles["input"]["label_text_color"] == "#666666"


@pytest.mark.django_db(transaction=True)
def test_update_element_style_ignores_wrong_block(data_fixture):
    """On a heading, button overrides should be ignored (wrong type)."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="h1", type="heading", value="Title", level=1),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            button=ButtonStyleOverride(background_color="#ff0000"),
        ),
        thought="test",
    )

    # Button overrides on a heading should be silently ignored, returning a warning
    assert result["status"] == "warning"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    # styles should not contain button block
    assert "button" not in (el.styles or {})


@pytest.mark.django_db(transaction=True)
def test_update_element_style_combined(data_fixture):
    """Box model + theme overrides in one call."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="btn", type="button", value="Go"),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            padding=20,
            border_color="#000000",
            border_size=1,
            button=ButtonStyleOverride(
                background_color="#0000ff",
                text_color="#ffffff",
            ),
        ),
        thought="test",
    )

    assert result["status"] == "ok"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    # Box model
    assert el.style_padding_top == 20
    assert el.style_border_top_color == "#000000"
    assert el.style_border_top_size == 1
    # Theme overrides
    assert el.styles["button"]["button_background_color"] == "#0000ff"
    assert el.styles["button"]["button_text_color"] == "#ffffff"


@pytest.mark.django_db(transaction=True)
def test_update_element_style_merges_existing_overrides(data_fixture):
    """Second style call should merge with existing overrides, not wipe them."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    el_result = create_display_elements(
        ctx,
        page_id=page.id,
        elements=[
            DisplayElementCreate(ref="btn", type="button", value="Go"),
        ],
        thought="test",
    )
    element_id = el_result["created_elements"][0]["id"]

    # First call: set font_size and background_color
    update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            button=ButtonStyleOverride(
                font_size=18,
                background_color="#0000ff",
            ),
        ),
        thought="test",
    )

    # Second call: only change text_color
    update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=element_id,
            button=ButtonStyleOverride(text_color="#ffffff"),
        ),
        thought="test",
    )

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(element_id)
    btn = el.styles["button"]
    # First call's values should still be present
    assert btn["button_font_size"] == 18
    assert btn["button_background_color"] == "#0000ff"
    # Second call's value should be added
    assert btn["button_text_color"] == "#ffffff"


@pytest.mark.django_db(transaction=True)
def test_update_element_style_menu_link_color(data_fixture):
    """Menu element link overrides should store under 'menu' key, not 'link'."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # Create header + menu
    result = create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(ref="hdr", type="header"),
            LayoutElementCreate(
                ref="nav",
                type="menu",
                parent_element="hdr",
                menu_items=[MenuItemCreate(name="Home", page_id=page.id)],
            ),
        ],
        thought="test",
    )
    menu_id = result["ref_to_id_map"]["nav"]

    # Set link color to red on menu
    style_result = update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=menu_id,
            link=LinkStyleOverride(text_color="#ff0000"),
        ),
        thought="test",
    )

    assert style_result["status"] == "ok"
    assert style_result["element_type"] == "menu"

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(menu_id)
    # Link props go under "menu" key for menu elements
    assert "menu" in el.styles
    assert el.styles["menu"]["link_text_color"] == "#ff0000"
    # Should NOT have a separate "link" key
    assert "link" not in el.styles


@pytest.mark.django_db(transaction=True)
def test_update_element_style_menu_button_and_link(data_fixture):
    """Menu element: both button and link overrides merge under 'menu' key."""

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    result = create_layout_elements(
        ctx,
        page_id=page.id,
        elements=[
            LayoutElementCreate(ref="hdr", type="header"),
            LayoutElementCreate(
                ref="nav",
                type="menu",
                parent_element="hdr",
                menu_items=[MenuItemCreate(name="Home", page_id=page.id)],
            ),
        ],
        thought="test",
    )
    menu_id = result["ref_to_id_map"]["nav"]

    update_element_style(
        ctx,
        page_id=page.id,
        style=ElementStyleUpdate(
            element_id=menu_id,
            button=ButtonStyleOverride(background_color="#0000ff"),
            link=LinkStyleOverride(text_color="#ff0000"),
        ),
        thought="test",
    )

    from baserow.contrib.builder.elements.handler import ElementHandler

    el = ElementHandler().get_element(menu_id)
    menu_styles = el.styles["menu"]
    assert menu_styles["button_background_color"] == "#0000ff"
    assert menu_styles["link_text_color"] == "#ff0000"


# ===========================================================================
# Table element property options tests
# ===========================================================================


@pytest.mark.django_db(transaction=True)
def test_table_element_auto_enables_filter_sort_search(data_fixture):
    """Table text columns referencing real fields get filter/sort/search enabled."""
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    email_field = data_fixture.create_text_field(table=table, name="Email")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    # Create a data source first
    ds_result = create_data_sources(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="ds1",
                name="People",
                type="list_rows",
                table_id=table.id,
            ),
        ],
        thought="test",
    )
    ds_id = ds_result["ref_to_id_map"]["ds1"]

    # Create a table with 2 text columns + 1 button column
    result = create_collection_elements(
        ctx,
        page_id=page.id,
        elements=[
            CollectionElementCreate(
                ref="tbl",
                type="table",
                data_source=ds_id,
                fields=[
                    TableFieldConfig(name="Name", type="text"),
                    TableFieldConfig(name="Email", type="text"),
                    TableFieldConfig(name="Actions", type="button", label="Edit"),
                ],
            ),
        ],
        thought="test",
    )

    table_element_id = result["ref_to_id_map"]["tbl"]

    from baserow.contrib.builder.elements.models import CollectionElementPropertyOptions

    options = list(
        CollectionElementPropertyOptions.objects.filter(
            element_id=table_element_id
        ).order_by("schema_property")
    )

    # Should have options for both text columns, not for the button column
    assert len(options) == 2

    schema_props = {o.schema_property for o in options}
    assert f"field_{name_field.id}" in schema_props
    assert f"field_{email_field.id}" in schema_props

    for opt in options:
        assert opt.filterable is True
        assert opt.sortable is True
        assert opt.searchable is True


@pytest.mark.django_db(transaction=True)
def test_update_table_columns_by_the_uids_list_elements_shows(
    data_fixture: Fixtures,
) -> None:
    """Columns created with the table can be removed and added by uid."""
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    data_fixture.create_text_field(table=table, name="Name")
    data_fixture.create_text_field(table=table, name="Email")
    phone = data_fixture.create_text_field(table=table, name="Phone")

    tool_helpers = create_fake_tool_helpers()
    ctx = make_test_ctx(user, workspace, tool_helpers)

    ds_result = create_data_sources(
        ctx,
        page_id=page.id,
        data_sources=[
            DataSourceCreate(
                ref="ds1", name="People", type="list_rows", table_id=table.id
            ),
        ],
        thought="test",
    )
    ds_id = ds_result["ref_to_id_map"]["ds1"]

    el_result = create_collection_elements(
        ctx,
        page_id=page.id,
        elements=[
            CollectionElementCreate(
                ref="tbl",
                type="table",
                data_source=ds_id,
                fields=[
                    TableFieldConfig(name="Name", type="text"),
                    TableFieldConfig(name="Email", type="text"),
                ],
            ),
        ],
        thought="test",
    )
    table_element_id = el_result["ref_to_id_map"]["tbl"]
    listed = list_elements(ctx, page_id=page.id, thought="test")
    columns = next(
        el["table_columns"] for el in listed["elements"] if el["id"] == table_element_id
    )
    email_uid = next(column["uid"] for column in columns if column["name"] == "Email")

    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(
            element_id=table_element_id,
            remove_table_columns=[email_uid],
            add_table_columns=[
                TableColumnAdd(name="Phone"),
                TableColumnAdd(name="Actions", type="button", label="Edit"),
            ],
        ),
        thought="test",
    )

    fields = list(
        TableElement.objects.get(id=table_element_id).fields.order_by("order")
    )
    assert [(field.name, field.type) for field in fields] == [
        ("Name", "text"),
        ("Phone", "text"),
        ("Actions", "button"),
    ]
    assert fields[1].config["value"]["formula"] == (
        f"get('current_record.field_{phone.id}')"
    )
    assert fields[2].config["label"]["formula"] == "'Edit'"
    assert result["removed_table_columns"] == [
        {"uid": email_uid, "name": "Email", "type": "text"}
    ]


def _page_listing_people(data_fixture: Fixtures) -> tuple[Any, Page, int, dict]:
    """
    Seed a page whose data source lists People, with their class names and photo.

    :param data_fixture: Creates the seed.
    :return: The tool context, the page, its data source id, and People's class
        names and photo fields by name.
    """

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    people = data_fixture.create_database_table(database=database, name="People")
    classes = data_fixture.create_database_table(database=database, name="Classes")
    class_name = data_fixture.create_text_field(
        table=classes, name="Class", primary=True
    )
    handler = FieldHandler()
    classes_link = handler.create_field(
        user, people, "link_row", name="Classes", link_row_table=classes
    )
    fields = {
        "Class names": handler.create_field(
            user,
            people,
            "lookup",
            name="Class names",
            through_field_id=classes_link.id,
            target_field_id=class_name.id,
        ),
        "Photo": data_fixture.create_file_field(table=people, name="Photo"),
    }
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, table=people
    )
    return make_test_ctx(user, workspace), page, data_source.id, fields


def _create_table(
    ctx: Any, page: Page, data_source: int | str, column_name: str
) -> dict[str, Any]:
    return create_collection_elements(
        ctx,
        page_id=page.id,
        elements=[
            CollectionElementCreate(
                ref="tbl",
                type="table",
                data_source=data_source,
                fields=[TableFieldConfig(name=column_name, type="text")],
            )
        ],
        thought="Show the people.",
    )


@pytest.mark.django_db(transaction=True)
def test_create_table_shows_each_item_of_a_list_field_named_like_a_column(
    data_fixture: Fixtures,
) -> None:
    ctx, page, data_source_id, fields = _page_listing_people(data_fixture)

    result = _create_table(ctx, page, data_source_id, "Class names")

    table = TableElement.objects.get(id=result["ref_to_id_map"]["tbl"])
    assert table.fields.get().config["value"]["formula"] == (
        f"get('current_record.field_{fields['Class names'].id}.*.value')"
    )


@pytest.mark.django_db(transaction=True)
def test_create_table_refuses_a_text_column_named_like_a_file_field(
    data_fixture: Fixtures,
) -> None:
    ctx, page, data_source_id, fields = _page_listing_people(data_fixture)

    result = _create_table(ctx, page, data_source_id, "Photo")

    assert result["created_elements"] == []
    assert result["errors"] == [
        f"tbl: Field {fields['Photo'].id} 'Photo' holds files, which a text column "
        "can't show. Show another field, or add an image column in the table's "
        "editor. No changes were applied."
    ]
    assert not TableElement.objects.filter(page=page).exists()


@pytest.mark.django_db(transaction=True)
def test_create_table_with_an_unknown_data_source_ref_is_refused(
    data_fixture: Fixtures,
) -> None:
    ctx, page, _, _ = _page_listing_people(data_fixture)

    result = _create_table(ctx, page, "people", "Class names")

    assert result["created_elements"] == []
    assert result["errors"] == [
        "tbl: Data source ref 'people' not found. Create the data source with "
        "create_data_sources first, or use an id from list_data_sources. No changes "
        "were applied."
    ]
    assert not TableElement.objects.filter(page=page).exists()


@pytest.mark.django_db(transaction=True)
def test_create_table_takes_a_data_source_id_sent_as_text(
    data_fixture: Fixtures,
) -> None:
    ctx, page, data_source_id, _ = _page_listing_people(data_fixture)

    result = _create_table(ctx, page, str(data_source_id), "Class names")

    table = TableElement.objects.get(id=result["ref_to_id_map"]["tbl"])
    assert table.data_source_id == data_source_id


# ===========================================================================
# User source tools tests
# ===========================================================================


@pytest.mark.django_db
def test_setup_user_source_new_table(data_fixture):
    """Create a user source with a brand-new users table."""

    from baserow.contrib.database.fields.models import Field
    from baserow.core.db import specific_iterator
    from baserow_enterprise.assistant.tools.builder.tools import setup_user_source
    from baserow_enterprise.builder.tools.types.user_source import (
        UserSourceSetup,
    )

    message_group = uuid4()
    session_id = "assistant-session"
    user = data_fixture.create_user(session_id=session_id, action_group=message_group)
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    database = data_fixture.create_database_application(user=user, workspace=workspace)

    ctx = make_test_ctx(user, workspace)
    result = setup_user_source(
        ctx,
        application_id=builder.id,
        setup=UserSourceSetup(
            name="App Users",
            database_id=database.id,
            roles=["Admin", "Editor"],
        ),
        thought="test",
    )

    assert "user_source_id" in result
    assert "table_id" in result
    assert "Admin" in result["roles"]
    assert "Editor" in result["roles"]

    # Verify table fields
    table_fields = list(
        specific_iterator(
            Field.objects.filter(table_id=result["table_id"])
            .order_by("order")
            .select_related("content_type")
        )
    )
    field_names = [f.name for f in table_fields]
    assert "Name" in field_names
    assert "Email" in field_names
    assert "Password" in field_names
    assert "Role" in field_names

    # Verify example rows (one per role)
    from baserow.contrib.database.table.models import Table

    table = Table.objects.get(id=result["table_id"])
    model = table.get_model()
    rows = list(model.objects.all())
    assert len(rows) == 2  # Admin + Editor

    # Verify user source has auth provider
    from baserow.core.user_sources.handler import UserSourceHandler

    us = UserSourceHandler().get_user_source(result["user_source_id"])
    assert us.table_id == result["table_id"]
    providers = list(us.auth_providers.all())
    assert len(providers) == 1

    # Verify login page was created with auth_form element
    assert "login_page_id" in result
    builder.refresh_from_db()
    assert builder.login_page_id == result["login_page_id"]

    from baserow.contrib.builder.elements.handler import ElementHandler
    from baserow.contrib.builder.pages.handler import PageHandler

    login_page = PageHandler().get_page(result["login_page_id"])
    elements = ElementHandler().get_elements(login_page)
    auth_forms = [e for e in elements if e.get_type().type == "auth_form"]
    assert len(auth_forms) == 1
    assert auth_forms[0].specific.user_source_id == result["user_source_id"]

    action = Action.objects.get(type="create_user_source")
    assert action.params["user_source_id"] == us.id
    assert action.user_id == user.id
    assert action.workspace_id == workspace.id
    assert action.session == session_id
    assert action.action_group == message_group
    assert action.scope == ApplicationActionScopeType.value(builder.id)

    entry = AuditLogEntry.objects.get(action_type="create_user_source")
    assert entry.actor_id == user.id
    assert entry.actor_type == UserSubjectType.type
    assert entry.workspace_id == workspace.id
    assert entry.action_command_type == "DO"
    assert entry.action_params == action.params


@pytest.mark.django_db
def test_setup_user_source_existing_table(data_fixture):
    """Use an existing table that has the required fields."""

    from baserow_enterprise.assistant.tools.builder.tools import setup_user_source
    from baserow_enterprise.builder.tools.types.user_source import (
        UserSourceSetup,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(database=database, name="Members")
    data_fixture.create_text_field(table=table, name="Name", primary=True)
    data_fixture.create_email_field(table=table, name="Email")
    data_fixture.create_password_field(table=table, name="Password")

    ctx = make_test_ctx(user, workspace)
    result = setup_user_source(
        ctx,
        application_id=builder.id,
        setup=UserSourceSetup(name="Members Source", table_id=table.id),
        thought="test",
    )

    assert result["table_id"] == table.id
    assert "user_source_id" in result

    from baserow.core.user_sources.handler import UserSourceHandler

    us = UserSourceHandler().get_user_source(result["user_source_id"])
    assert us.table_id == table.id


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name,email,password,message",
    [
        ("text", "email", "text", "field named 'Password'"),
        ("text", "number", "password", "missing required fields: email"),
        ("date", "email", "password", "missing required fields: name"),
    ],
    ids=["password", "email", "name"],
)
def test_setup_user_source_reports_a_field_of_the_wrong_type(
    data_fixture, name, email, password, message
):
    from baserow_enterprise.assistant.tools.builder.tools import setup_user_source
    from baserow_enterprise.builder.tools.types.user_source import UserSourceSetup

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(database=database, name="People")
    getattr(data_fixture, f"create_{name}_field")(
        table=table, name="Name", primary=True
    )
    getattr(data_fixture, f"create_{email}_field")(table=table, name="Email")
    getattr(data_fixture, f"create_{password}_field")(table=table, name="Password")

    result = setup_user_source(
        make_test_ctx(user, workspace),
        application_id=builder.id,
        setup=UserSourceSetup(name="People", table_id=table.id),
        thought="test",
    )

    assert message in result["error"]
    assert table.field_set.count() == 3


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_redo_setup_user_source_with_new_login_page(data_fixture):
    from baserow_enterprise.assistant.tools.builder.tools import setup_user_source
    from baserow_enterprise.builder.tools.types.user_source import UserSourceSetup

    session_id = "assistant-session"
    user = data_fixture.create_user(session_id=session_id, action_group=uuid4())
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    data_fixture.create_text_field(table=table, name="Name", primary=True)
    data_fixture.create_email_field(table=table, name="Email")
    data_fixture.create_password_field(table=table, name="Password")

    result = setup_user_source(
        make_test_ctx(user, workspace),
        application_id=builder.id,
        setup=UserSourceSetup(name="Members", table_id=table.id),
        thought="test",
    )
    scopes = [ApplicationActionScopeType.value(builder.id)]
    page_id = result["login_page_id"]
    builder.refresh_from_db()
    assert builder.login_page_id == page_id
    ActionHandler.undo(user, scopes, session_id)

    builder.refresh_from_db()
    assert UserSource.objects_and_trash.get(id=result["user_source_id"]).trashed
    assert not Integration.objects_and_trash.get(application=builder).trashed
    assert builder.login_page_id is None
    assert not Page.objects.filter(id=page_id).exists()

    ActionHandler.redo(user, scopes, session_id)
    builder.refresh_from_db()
    assert builder.login_page_id == page_id
    assert Page.objects.filter(id=page_id).exists()
    assert UserSource.objects.filter(id=result["user_source_id"]).exists()


@pytest.mark.django_db(transaction=True)
def test_setup_user_source_existing_table_creates_password_field(data_fixture):
    """If the existing table lacks a password field, one is created."""

    from baserow.contrib.database.fields.models import Field
    from baserow.core.db import specific_iterator
    from baserow_enterprise.assistant.tools.builder.tools import setup_user_source
    from baserow_enterprise.builder.tools.types.user_source import (
        UserSourceSetup,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    table = data_fixture.create_database_table(database=database, name="People")
    data_fixture.create_text_field(table=table, name="Name", primary=True)
    data_fixture.create_email_field(table=table, name="Email")
    # No password field

    ctx = make_test_ctx(user, workspace)
    result = setup_user_source(
        ctx,
        application_id=builder.id,
        setup=UserSourceSetup(name="People Source", table_id=table.id),
        thought="test",
    )

    assert result["table_id"] == table.id

    # Verify password field was created
    table_fields = list(
        specific_iterator(
            Field.objects.filter(table=table)
            .order_by("order")
            .select_related("content_type")
        )
    )
    from baserow.contrib.database.fields.models import PasswordField

    password_fields = [f for f in table_fields if isinstance(f, PasswordField)]
    assert len(password_fields) == 1
    assert password_fields[0].name == "Password"


def test_data_source_type_folds_registered_name():
    ds = DataSourceCreate(
        ref="d", name="Products", type="local_baserow_list_rows", table_id=1
    )
    assert ds.type == "list_rows"


def test_data_source_dedup_matches_the_registered_type():
    ds = DataSourceCreate(ref="d", name="Products", type="list_rows", table_id=5)
    existing = DataSourceItem(
        id=1, name="Existing", type="local_baserow_list_rows", table_id=5
    )
    assert ds.matches_existing(existing)


@pytest.mark.django_db(transaction=True)
def test_update_record_selector_allows_multiple_selection(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    selector = data_fixture.create_builder_record_selector_element(
        page=page, multiple=False
    )
    ctx = make_test_ctx(user, workspace, create_fake_tool_helpers())

    result = update_element(
        ctx,
        page_id=page.id,
        element=ElementUpdate(element_id=selector.id, label="Owners", multiple=True),
        thought="test",
    )

    selector.refresh_from_db()
    assert result["status"] == "ok"
    assert selector.multiple is True
    assert selector.label["formula"] == "'Owners'"


@pytest.mark.django_db
def test_create_pages_returns_a_taken_path_to_the_model(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    taken = data_fixture.create_builder_page(builder=builder, name="Home", path="/")

    result = create_pages(
        make_test_ctx(user, workspace),
        application_id=builder.id,
        pages=[
            PageCreate(name="About", path="/about"),
            PageCreate(name="Start", path="/"),
        ],
        thought="Create the pages",
    )

    assert result["errors"] == [
        f"Start: The path '/' is already used by page {taken.id} ('Home'). This "
        "page was not created. Pick another path."
    ]
    assert Page.objects.filter(builder=builder, path="/about").exists()


@pytest.mark.django_db
def test_update_page_returns_a_taken_path_to_the_model(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    taken = data_fixture.create_builder_page(builder=builder, name="Home", path="/")
    page = data_fixture.create_builder_page(
        builder=builder, name="About", path="/about"
    )

    with pytest.raises(ToolInputError, match=f"page {taken.id}"):
        update_page(
            make_test_ctx(user, workspace),
            page=PageUpdate(page_id=page.id, path="/"),
            thought="Move the page",
        )

    page.refresh_from_db()
    assert page.path == "/about"


@pytest.mark.django_db
def test_create_pages_rejects_two_new_pages_with_the_same_path(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)

    with pytest.raises(
        ToolInputError,
        match="'About' at '/about/:id' and 'Team' at '/about/:slug' use the same",
    ):
        create_pages(
            make_test_ctx(user, workspace),
            application_id=builder.id,
            pages=[
                PageCreate(name="About", path="/about/:id"),
                PageCreate(name="Team", path="/about/:slug"),
            ],
            thought="Create the pages",
        )

    assert not Page.objects.filter(builder=builder, name="About").exists()


@pytest.mark.django_db
def test_create_pages_names_a_trashed_page_that_holds_the_path(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    trashed = data_fixture.create_builder_page(
        builder=builder, name="Old about", path="/about", trashed=True
    )

    result = create_pages(
        make_test_ctx(user, workspace),
        application_id=builder.id,
        pages=[PageCreate(name="About", path="/about")],
        thought="Create the page",
    )

    assert (
        f"page {trashed.id} ('Old about'), which is in the trash"
        in (result["errors"][0])
    )


@pytest.mark.django_db
def test_update_page_path_params_on_a_taken_path_is_returned_to_the_model(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    taken = data_fixture.create_builder_page(
        builder=builder, name="Product", path="/product/:id"
    )
    # An import can leave two pages on clashing paths.
    page = data_fixture.create_builder_page(
        builder=builder, name="Item", path="/product/:slug"
    )

    with pytest.raises(ToolInputError, match=f"page {taken.id}"):
        update_page(
            make_test_ctx(user, workspace),
            page=PageUpdate(
                page_id=page.id, path_params=[PagePathParam(name="slug", type="text")]
            ),
            thought="Change the parameter type",
        )


@pytest.mark.django_db
def test_update_page_returns_an_invalid_path_to_the_model(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(
        builder=builder,
        name="Product",
        path="/product/:id",
        path_params=[{"name": "id", "type": "text"}],
    )

    with pytest.raises(ToolInputError, match="Nothing was changed"):
        update_page(
            make_test_ctx(user, workspace),
            page=PageUpdate(page_id=page.id, path="/product/:id/:id"),
            thought="Repeat the parameter",
        )

    page.refresh_from_db()
    assert page.path == "/product/:id"


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "trashed, visibility, existing_form, expected_path, reuses_page, forms",
    [
        (False, "all", None, "/login", True, 1),
        (False, "all", "unbound", "/login", True, 1),
        (False, "all", "other", "/login", True, 2),
        (False, "logged-in", None, "/login-1", False, 1),
        (True, "all", None, "/login-1", False, 1),
    ],
)
def test_setup_user_source_puts_the_login_form_on_the_login_path(
    data_fixture, trashed, visibility, existing_form, expected_path, reuses_page, forms
):
    from baserow_enterprise.assistant.tools.builder.tools import setup_user_source
    from baserow_enterprise.builder.elements.element_types import (
        AuthFormElementType,
    )
    from baserow_enterprise.builder.elements.models import AuthFormElement
    from baserow_enterprise.builder.tools.types.user_source import (
        UserSourceSetup,
    )

    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    database = data_fixture.create_database_application(user=user, workspace=workspace)
    existing = data_fixture.create_builder_page(
        builder=builder,
        name="Sign in",
        path="/login",
        trashed=trashed,
        visibility=visibility,
    )
    if existing_form is not None:
        other = (
            data_fixture.create_user_source_with_first_type(application=builder)
            if existing_form == "other"
            else None
        )
        data_fixture.create_builder_element(
            AuthFormElementType, page=existing, user_source=other
        )

    result = setup_user_source(
        make_test_ctx(user, workspace),
        application_id=builder.id,
        setup=UserSourceSetup(name="App Users", database_id=database.id),
        thought="Add logins",
    )

    login_page = Page.objects.get(id=result["login_page_id"])
    assert login_page.path == expected_path
    assert (login_page.id == existing.id) is reuses_page
    login_forms = AuthFormElement.objects.filter(page=login_page)
    assert login_forms.count() == forms
    assert login_forms.filter(user_source_id=result["user_source_id"]).count() == 1
    builder.refresh_from_db()
    assert builder.login_page_id == login_page.id


@pytest.mark.django_db
def test_update_element_refuses_a_new_target_that_does_not_fit_a_link(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    start = data_fixture.create_builder_page(
        builder=builder,
        name="Product",
        path="/products/:id",
        path_params=[{"name": "id", "type": "text"}],
    )
    target = data_fixture.create_builder_page(
        builder=builder, name="Plain", path="/plain"
    )
    link = data_fixture.create_builder_link_element(
        page=page,
        navigation_type="page",
        navigate_to_page_id=start.id,
        page_parameters=[{"name": "id", "value": "'1'"}],
    )

    with pytest.raises(ToolInputError, match="Give link_page_parameters for that page"):
        update_element(
            make_test_ctx(user, workspace),
            page_id=page.id,
            element=ElementUpdate(element_id=link.id, navigate_to_page_id=target.id),
            thought="test",
        )

    link.refresh_from_db()
    assert link.navigate_to_page_id == start.id


@pytest.mark.django_db
def test_create_display_elements_refuses_a_link_without_the_parameters_of_its_page(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    page = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    target = data_fixture.create_builder_page(
        builder=builder,
        name="Product",
        path="/products/:id",
        path_params=[{"name": "id", "type": "text"}],
    )

    result = create_display_elements(
        make_test_ctx(user, workspace),
        page_id=page.id,
        elements=[
            DisplayElementCreate(
                ref="go", type="link", value="Go", navigate_to_page_id=target.id
            )
        ],
        thought="test",
    )

    assert "missing: id" in result["errors"][0]
    assert not LinkElement.objects.filter(page=page).exists()


@pytest.mark.django_db
def test_style_and_move_refuse_an_element_of_another_page(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    builder = data_fixture.create_builder_application(user=user, workspace=workspace)
    home = data_fixture.create_builder_page(builder=builder, name="Home", path="/home")
    other = data_fixture.create_builder_page(builder=builder, name="Other", path="/o")
    heading = data_fixture.create_builder_heading_element(page=other)
    ctx = make_test_ctx(user, workspace, create_fake_tool_helpers())

    with pytest.raises(ToolInputError, match=f"Element with ID {heading.id} not"):
        update_element_style(
            ctx,
            page_id=home.id,
            style=ElementStyleUpdate(element_id=heading.id, padding=30),
            thought="test",
        )

    result = move_elements(
        ctx,
        page_id=home.id,
        moves=[ElementMove(element_id=heading.id)],
        thought="test",
    )
    assert result["moved_elements"] == []
    assert result["errors"] == [
        f"{heading.id}: Element not found on page {home.id}. Use list_elements to "
        "find valid element IDs."
    ]
