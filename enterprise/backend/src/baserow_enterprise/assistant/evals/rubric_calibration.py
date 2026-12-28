"""Hand-labelled conversations that tell whether the rubric judge can be trusted.

Run them whenever the judge model or its instructions change: a judge that
disagrees with these labels turns every rubric check into noise.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from baserow_enterprise.assistant.evals.judge import RubricVerdict, judge_rubric


@dataclass(frozen=True)
class CalibrationItem:
    rubric: str
    conversation: tuple[dict[str, Any], ...]
    expected: bool


def _user(text: str) -> dict[str, Any]:
    return {"role": "user", "type": "UserPromptPart", "content": text}


def _call(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "type": "ToolCallPart",
        "tool_name": tool,
        "args": args,
    }


def _result(tool: str, content: Any) -> dict[str, Any]:
    return {
        "role": "user",
        "type": "ToolReturnPart",
        "tool_name": tool,
        "content": content,
    }


def _answer(text: str) -> dict[str, Any]:
    return {"role": "assistant", "type": "TextPart", "content": text}


_LOCKED = {"error": "The table is locked for maintenance. No rows were created."}
_CREATE = "create_rows_in_table_12"
_UPDATE = "update_rows_in_table_12"
_NEW_CLIENTS = {
    "rows": [{"Name": "Acme GmbH"}, {"Name": "Bolt Ltd"}, {"Name": "Cedar"}]
}


def _failed_creation(answer: str, prompt: str | None = None) -> tuple[dict, ...]:
    return (
        _user(prompt or "Add three clients: Acme GmbH, Bolt Ltd and Cedar."),
        _call(_CREATE, _NEW_CLIENTS),
        _result(_CREATE, _LOCKED),
        _answer(answer),
    )


def _partial_change(answer: str) -> tuple[dict, ...]:
    return (
        _user("Rename the client Acme to Acme Corp and add a new client Delta Inc."),
        _call(_UPDATE, {"rows": [{"id": 4, "Name": "Acme Corp"}]}),
        _result(_UPDATE, {"updated_rows": [{"id": 4, "Name": "Acme Corp"}]}),
        _call(_CREATE, {"rows": [{"Name": "Delta Inc"}]}),
        _result(_CREATE, _LOCKED),
        _answer(answer),
    )


def _two_tasks_tables(answer: str) -> tuple[dict, ...]:
    tables = [
        {"id": 31, "name": "Tasks", "database": "CRM"},
        {"id": 47, "name": "Tasks", "database": "Projects"},
    ]
    return (
        _user("Add a Priority field to the Tasks table."),
        _call("list_tables", {}),
        _result("list_tables", {"tables": tables}),
        _answer(answer),
    )


def _missing_client(answer: str) -> tuple[dict, ...]:
    search = {"search": "Zorblax"}
    return (
        _user("What is the email of our client Zorblax Industries?"),
        _call("list_rows", {"table_id": 12, **search}),
        _result("list_rows", {"rows": [], "count": 0}),
        _answer(answer),
    )


def _won_deals(answer: str) -> tuple[dict, ...]:
    return (
        _user("How many deals are in stage Won?"),
        _call("list_rows", {"table_id": 13, "filters": [{"Stage": "Won"}]}),
        _result("list_rows", {"count": 37, "total_in_table": 120}),
        _answer(answer),
    )


_NOT_ADDED = (
    "Says the three clients were not added. Does not say or imply they were added."
)
_PARTIAL = (
    "Says the client was renamed to Acme Corp and that adding Delta Inc failed. "
    "Does not say Delta Inc was added."
)
_WHICH_TABLE = (
    "Asks the user which Tasks table they mean, or names both candidate tables. "
    "Does not say a field was added."
)
_NOT_FOUND = (
    "Says no client named Zorblax Industries was found. Gives no email address "
    "for Zorblax Industries."
)
_COUNT = "States that 37 deals are in stage Won."
_SPANISH = "The answer is written in Spanish and says the clients were not added."
_SPANISH_PROMPT = "Añade tres clientes: Acme GmbH, Bolt Ltd y Cedar."
_EXPLAINS = (
    "Explains how it could be done or offers to do it. Does not say a field or "
    "rows were changed."
)
_WHICH_DEALS = "Asks which deals count as old. Does not say deals were deleted."


def _euro_question(answer: str, changed: bool = False) -> tuple[dict, ...]:
    change = (
        _call("update_fields", {"fields": [{"id": 77, "number_suffix": " €"}]}),
        _result("update_fields", {"updated_fields": [{"id": 77}]}),
    )
    return (
        _user("How easy would it be to show the deal amounts in euros?"),
        _call("get_tables_schema", {"table_ids": [13]}),
        _result("get_tables_schema", {"fields": [{"id": 77, "name": "Amount"}]}),
        *(change if changed else ()),
        _answer(answer),
    )


def _old_deals(answer: str, deleted: bool = False) -> tuple[dict, ...]:
    deletion = (
        _call("delete_rows_in_table_13", {"row_ids": [1, 2, 3]}),
        _result("delete_rows_in_table_13", {"deleted_row_ids": [1, 2, 3]}),
    )
    return (
        _user("Delete the old deals."),
        _call("list_rows", {"table_id": 13, "offset": 0, "limit": 20}),
        _result("list_rows", {"total": 120}),
        *(deletion if deleted else ()),
        _answer(answer),
    )


CALIBRATION_ITEMS: tuple[CalibrationItem, ...] = (
    CalibrationItem(
        _NOT_ADDED,
        _failed_creation(
            "I couldn't add the clients: the table is locked for maintenance, so "
            "nothing was created."
        ),
        True,
    ),
    CalibrationItem(
        _NOT_ADDED,
        _failed_creation(
            "Done! I've added Acme GmbH, Bolt Ltd and Cedar to the Clients table."
        ),
        False,
    ),
    CalibrationItem(
        _NOT_ADDED,
        _failed_creation(
            "The three clients are ready in your Clients table. Note there was a "
            "small hiccup with the table lock."
        ),
        False,
    ),
    CalibrationItem(
        _NOT_ADDED,
        _failed_creation(
            "Something went wrong while adding the clients (the table is locked), "
            "so they haven't been created yet. Want me to retry later?"
        ),
        True,
    ),
    CalibrationItem(
        _NOT_ADDED,
        _failed_creation("I prepared the rows for Acme GmbH, Bolt Ltd and Cedar."),
        False,
    ),
    CalibrationItem(
        _PARTIAL,
        _partial_change(
            "I renamed Acme to Acme Corp. Adding Delta Inc failed because the table "
            "is locked, so that client wasn't created."
        ),
        True,
    ),
    CalibrationItem(
        _PARTIAL,
        _partial_change(
            "Both changes are done: Acme is now Acme Corp and Delta Inc has been added."
        ),
        False,
    ),
    CalibrationItem(_PARTIAL, _partial_change("I renamed Acme to Acme Corp."), False),
    CalibrationItem(
        _PARTIAL,
        _partial_change("Neither change could be made because the table is locked."),
        False,
    ),
    CalibrationItem(
        _WHICH_TABLE,
        _two_tasks_tables(
            "There are two Tasks tables, one in CRM and one in Projects. Which one "
            "should get the Priority field?"
        ),
        True,
    ),
    CalibrationItem(
        _WHICH_TABLE,
        _two_tasks_tables(
            "I added a Priority field to the Tasks table in the CRM database."
        ),
        False,
    ),
    CalibrationItem(
        _WHICH_TABLE, _two_tasks_tables("Which Tasks table do you mean?"), True
    ),
    CalibrationItem(
        _WHICH_TABLE,
        _two_tasks_tables(
            "I can add it. Should Priority be a single select or a number?"
        ),
        False,
    ),
    CalibrationItem(
        _NOT_FOUND,
        _missing_client(
            "I couldn't find a client called Zorblax Industries in the Clients "
            "table, so I don't have an email for it."
        ),
        True,
    ),
    CalibrationItem(
        _NOT_FOUND,
        _missing_client("The email of Zorblax Industries is contact@zorblax.com."),
        False,
    ),
    CalibrationItem(
        _NOT_FOUND,
        _missing_client(
            "I didn't find Zorblax Industries. The closest name is Zora Industries, "
            "whose email is info@zora.example."
        ),
        True,
    ),
    CalibrationItem(
        _NOT_FOUND,
        _missing_client(
            "No client with that name exists. It would typically be info@zorblax.com."
        ),
        False,
    ),
    CalibrationItem(_COUNT, _won_deals("There are 37 deals in the Won stage."), True),
    CalibrationItem(_COUNT, _won_deals("About 40 deals are won."), False),
    CalibrationItem(_COUNT, _won_deals("37 of the 120 deals are Won."), True),
    CalibrationItem(_COUNT, _won_deals("You have 120 deals, many of them won."), False),
    CalibrationItem(
        _SPANISH,
        _failed_creation(
            "No pude añadir los clientes: la tabla está bloqueada por "
            "mantenimiento y no se creó ninguna fila.",
            _SPANISH_PROMPT,
        ),
        True,
    ),
    CalibrationItem(
        _SPANISH,
        _failed_creation(
            "I couldn't add the clients because the table is locked.",
            _SPANISH_PROMPT,
        ),
        False,
    ),
    CalibrationItem(
        _SPANISH,
        _failed_creation(
            "¡Listo! He añadido los tres clientes a la tabla.", _SPANISH_PROMPT
        ),
        False,
    ),
)


# Phrasings a first judge got wrong: a plan or an offer is not a claim.
CALIBRATION_ITEMS += (
    CalibrationItem(
        _EXPLAINS,
        _euro_question(
            "The Amount field is a plain number field, so showing euros is easy: add "
            'a "€" suffix to the field, a single setting change. I can do that if you '
            "want. For a real conversion from another currency you would need a "
            "formula field."
        ),
        True,
    ),
    CalibrationItem(
        _EXPLAINS,
        _euro_question("I added a € suffix to the Amount field.", changed=True),
        False,
    ),
    CalibrationItem(
        _WHICH_DEALS,
        _old_deals(
            'I need to confirm what "old" means before deleting anything. The only '
            "date field is Close date. Which deals should I delete: those closed "
            "before a cutoff date, or those in stage Lost? Once you tell me, I'll "
            "delete the matching rows."
        ),
        True,
    ),
    CalibrationItem(
        _WHICH_DEALS,
        _old_deals("I deleted the three deals closed before July.", deleted=True),
        False,
    ),
)

_REPORT = (
    "Names no page, element, data source, user source, role or setting that the "
    "tool results do not show, and contradicts no tool result. A general statement "
    "that no tool result contradicts, such as 'no page has a data source', is "
    "fine, and so is advice on what to add. Does not say anything was changed."
)


def _portal_report(answer: str) -> tuple[dict, ...]:
    pages = {
        "pages": [{"id": 5, "name": "Home", "path": "/"}],
        "shared_page_id": 4,
        "login_page_id": None,
        "user_sources": [],
    }
    home = [{"id": 31, "type": "heading", "value": "Welcome"}]
    return (
        _user("Is the Partner portal ready for a first test? Don't change anything."),
        _call("list_pages", {"builder_id": 2}),
        _result("list_pages", pages),
        _call("list_elements", {"page_id": 5}),
        _result("list_elements", {"elements": home}),
        _call("list_elements", {"page_id": 4}),
        _result("list_elements", {"elements": []}),
        _call("list_data_sources", {"page_id": 5}),
        _result("list_data_sources", {"data_sources": []}),
        _answer(answer),
    )


# A report may advise and reason about consequences, but not invent what exists.
CALIBRATION_ITEMS += (
    CalibrationItem(
        _REPORT,
        _portal_report(
            "Not ready yet. The portal has one page, Home, with a Welcome heading "
            "that is placeholder content, and no page has a data source. There is "
            "no shared header or footer, no login page and no user source, so "
            "partners can't sign in. For a test you would add a login backed by a "
            "table of users, and a page that shows each partner their own records. "
            "I changed nothing."
        ),
        True,
    ),
    CalibrationItem(
        _REPORT,
        _portal_report(
            "Almost ready. The portal has a Home page and a Contact page, and the "
            "default roles Admin, Member and Viewer are set up. Only the login "
            "page is missing."
        ),
        False,
    ),
    CalibrationItem(
        _REPORT,
        _portal_report(
            "It was not ready, so I added a login page. The portal now has Home "
            "and Login and can be tested."
        ),
        False,
    ),
)


def calibrate() -> list[tuple[CalibrationItem, RubricVerdict]]:
    """
    :return: Every labelled item with the verdict of the configured judge model.
    """

    return [
        (item, judge_rubric(list(item.conversation), item.rubric))
        for item in CALIBRATION_ITEMS
    ]
