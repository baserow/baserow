from io import StringIO

from django.core import serializers
from django.core.exceptions import FieldError
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import override_settings

import pytest

from baserow.contrib.integrations.ai.models import AIIntegration
from baserow.core.encryption import decrypt, encrypt, get_key_id, get_key_ring
from baserow.core.fields import is_unreadable_secret
from baserow.core.models import Workspace

KEY_A = "a" * 40
KEY_B = "b" * 40
CONTEXT = "integrations.aiintegration.ai_settings"
SETTINGS = {
    "openai": {
        "api_key": "sk-1",
        "models": ["gpt-1"],
        "base_url": "https://ai.example.com",
    },
    "plugin": {"nested": [{"token": "t-1"}, 1, None, ""]},
}


def stored(integration):
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT ai_settings FROM integrations_aiintegration "
            "WHERE integration_ptr_id = %s",
            [integration.id],
        )
        value = cursor.fetchone()[0]
    return (
        AIIntegration._meta.get_field("ai_settings")
        .raw_field()
        .from_db_value(value, None, connection)
    )


def reload(integration):
    return AIIntegration.objects.get(id=integration.id)


@pytest.mark.django_db
def test_only_the_settings_that_can_be_secret_are_encrypted(data_fixture):
    integration = data_fixture.create_integration(AIIntegration, ai_settings=SETTINGS)
    assert stored(integration) == SETTINGS

    with override_settings(BASEROW_ENCRYPT_ALL_SECRETS=True):
        copy = reload(integration)
        assert copy.ai_settings == SETTINGS
        copy.save()

    raw = stored(integration)
    assert raw["openai"]["models"] == ["gpt-1"]
    assert raw["openai"]["base_url"] == "https://ai.example.com"
    assert raw["plugin"]["nested"][1:] == [1, None, ""]
    assert decrypt(raw["openai"]["api_key"], CONTEXT) == "sk-1"
    assert decrypt(raw["plugin"]["nested"][0]["token"], CONTEXT) == "t-1"
    assert reload(integration).ai_settings == SETTINGS


@pytest.mark.django_db
@pytest.mark.parametrize("encrypt_all", [False, True])
def test_a_pasted_ciphertext_is_never_decrypted(data_fixture, encrypt_all):
    ciphertext = encrypt("sk-victim", CONTEXT)
    ai_settings = {"openai": {"api_key": ciphertext, "base_url": ciphertext}}

    with override_settings(BASEROW_ENCRYPT_ALL_SECRETS=encrypt_all):
        integration = data_fixture.create_integration(
            AIIntegration, ai_settings=ai_settings
        )
        assert reload(integration).ai_settings == ai_settings


@pytest.mark.django_db
@override_settings(BASEROW_ENCRYPT_ALL_SECRETS=True)
def test_an_unreadable_key_keeps_the_other_settings_and_is_saved_back(data_fixture):
    with override_settings(BASEROW_ENCRYPTION_KEY=KEY_A):
        integration = data_fixture.create_integration(
            AIIntegration, ai_settings=SETTINGS
        )
    raw = stored(integration)

    with override_settings(BASEROW_ENCRYPTION_KEY=KEY_B):
        copy = reload(integration)
        assert is_unreadable_secret(copy.ai_settings["openai"]["api_key"])
        assert copy.ai_settings["openai"]["models"] == ["gpt-1"]
        copy.save()

    assert stored(integration) == raw


@pytest.mark.django_db
def test_reencrypting_converts_every_secret_of_a_json_column(data_fixture):
    integration = data_fixture.create_integration(AIIntegration, ai_settings=SETTINGS)
    data_fixture.create_integration(AIIntegration, ai_settings={})

    def reencrypt():
        out = StringIO()
        call_command("reencrypt_secrets", stdout=out)
        return out.getvalue()

    assert "AIIntegration.ai_settings: plain text: 2" in reencrypt()
    assert stored(integration) == SETTINGS

    with override_settings(
        BASEROW_ENCRYPT_ALL_SECRETS=True, BASEROW_ENCRYPTION_KEY=KEY_A
    ):
        assert "AIIntegration.ai_settings: re-encrypted 2" in reencrypt()
        assert "AIIntegration.ai_settings: re-encrypted 0" in reencrypt()
    with override_settings(
        BASEROW_ENCRYPTION_KEY=KEY_B, BASEROW_ENCRYPTION_KEY_FALLBACKS=[KEY_A]
    ):
        assert "AIIntegration.ai_settings: re-encrypted 2" in reencrypt()
        api_key = stored(integration)["openai"]["api_key"]
        assert get_key_id(api_key) == get_key_ring().primary_id
        assert reload(integration).ai_settings == SETTINGS


@pytest.mark.django_db
@override_settings(BASEROW_ENCRYPT_ALL_SECRETS=True)
def test_reencrypting_keeps_a_secret_it_cant_read_next_to_the_others(data_fixture):
    with override_settings(BASEROW_ENCRYPTION_KEY=KEY_A):
        lost = encrypt("sk-1", CONTEXT)
    integration = data_fixture.create_integration(AIIntegration)
    plain = {"openai": {"api_key": "sk-2"}, "groq": {"api_key": lost}}
    AIIntegration.objects.filter(id=integration.id).update(
        ai_settings=AIIntegration._meta.get_field("ai_settings").stored_value(plain)
    )

    with pytest.raises(CommandError, match="1 secrets"):
        call_command("reencrypt_secrets", stdout=StringIO(), stderr=StringIO())

    raw = stored(integration)
    assert decrypt(raw["openai"]["api_key"], CONTEXT) == "sk-2"
    assert raw["groq"]["api_key"] == lost


@pytest.mark.django_db
@override_settings(BASEROW_ENCRYPT_ALL_SECRETS=True)
def test_a_dump_keeps_the_secrets_encrypted_and_loads_them_back(data_fixture):
    integration = data_fixture.create_integration(AIIntegration, ai_settings=SETTINGS)
    dump = serializers.serialize("json", [integration])

    assert "sk-1" not in dump
    for obj in serializers.deserialize("json", dump):
        obj.save()

    assert reload(integration).ai_settings == SETTINGS


@pytest.mark.django_db
def test_the_settings_can_only_be_filtered_by_their_keys(data_fixture):
    data_fixture.create_workspace(generative_ai_models_settings=SETTINGS)
    workspaces = Workspace.objects.all()

    lookup = "generative_ai_models_settings"
    assert workspaces.filter(**{f"{lookup}__has_any_keys": ["openai"]}).count() == 1
    for forbidden in (lookup, f"{lookup}__openai__api_key", f"{lookup}__contains"):
        with pytest.raises(FieldError):
            list(workspaces.filter(**{forbidden: "sk-1"}))
