import json

from baserow.contrib.database.fields.operations import (
    ListFieldsOperationType,
)
from baserow.contrib.database.tools.tables import (
    get_table,
    get_tables_schema,
)
from baserow.core.generative_ai.lifecycle import run_agent_sync_with_model
from baserow_enterprise.assistant.model_profiles import UTILITY

FILTER_FORMAT = (
    "Each condition has field_id, type, operator, and value. For example, a text "
    'field with id 12 uses {"field_id": 12, "type": "text", "operator": "equal", '
    '"value": "In review"}. Use the real field IDs and field types from the supplied '
    "schema, including primary_field. For a formula use its scalar result type "
    "(formula_type), using text for char and url. Keep the formula field's own ID. "
    "The comparison belongs in operator. "
    "For a select field use option labels, and for date filters specify mode."
)


def generate(agent, profile, prompt, **context):
    return run_agent_sync_with_model(
        agent,
        json.dumps({"request": prompt, **context}, ensure_ascii=False),
        model=profile.create_model(),
        model_settings=profile.get_settings(UTILITY),
        timeout_seconds=90,
    ).output


def editor_result(summary, changed=False, **data):
    return {"summary": summary, "changed": changed, "result": data}


def table_schema(ctx, table_id):
    table = get_table(ctx, table_id, ListFieldsOperationType.type)
    return [item.model_dump(mode="json") for item in get_tables_schema([table], True)]
