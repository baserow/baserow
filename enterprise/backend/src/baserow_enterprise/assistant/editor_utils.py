import json

from baserow.core.generative_ai.lifecycle import run_agent_sync_with_model
from baserow_enterprise.assistant.model_profiles import UTILITY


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
