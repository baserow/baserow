"""
Every column that may hold a secret is either encrypted or listed here. See
docs/technical/encrypted-secrets.md to choose how to store a new one.
"""

import re

from django.apps import apps
from django.db.models import BinaryField, CharField, JSONField, TextField

from baserow.core.fields import EncryptedTextField

SECRET_NAME = re.compile(
    r"secret|token|password|passphrase|credential|private_key|api_key|signature"
    r"|^(key|session)$"
)

STILL_PLAIN_TEXT = {
    "baserow_enterprise.FacebookAuthProviderModel.secret",
    "baserow_enterprise.GitHubAuthProviderModel.secret",
    "baserow_enterprise.GitHubIssuesDataSync.github_issues_api_token",
    "baserow_enterprise.GitLabAuthProviderModel.secret",
    "baserow_enterprise.GitLabIssuesDataSync.gitlab_access_token",
    "baserow_enterprise.GoogleAuthProviderModel.secret",
    "baserow_enterprise.HubSpotContactsDataSync.hubspot_access_token",
    "baserow_enterprise.JiraIssuesDataSync.jira_api_token",
    "baserow_enterprise.OpenIdConnectAppAuthProviderModel.secret",
    "baserow_enterprise.OpenIdConnectAuthProviderModel.secret",
    "core.AIProviderConfig.api_key",
    "core.ImportExportTrustedSource.private_key",
    "core.TOTPAuthProviderModel.provisioning_qr_code",
    "core.TOTPAuthProviderModel.provisioning_url",
    "core.TOTPAuthProviderModel.secret",
    "core.Workspace.generative_ai_models_settings",
    "database.AirtableImportJob.session",
    "database.AirtableImportJob.session_signature",
    "database.ICalCalendarDataSync.ical_url",
    "database.PostgreSQLDataSync.postgresql_password",
    "database.TableWebhookHeader.value",
    "integrations.AIIntegration.ai_settings",
    "integrations.SMTPIntegration.password",
}

HASHED = "hashed"
LOOKED_UP = "looked up by value"
NOT_A_SECRET = "not a secret"  # nosec B105
NEVER_ENCRYPTED = {
    "baserow_enterprise.OpenIdConnectAppAuthProviderModel.access_token_url": NOT_A_SECRET,
    "baserow_enterprise.OpenIdConnectAuthProviderModel.access_token_url": NOT_A_SECRET,
    "baserow_enterprise.PublicChatAgentChannel.password": HASHED,
    "core.Action.session": NOT_A_SECRET,
    "core.BlacklistedToken.hashed_token": HASHED,
    "core.MCPEndpoint.key": LOOKED_UP,
    "core.Template.private_link_token": LOOKED_UP,
    "core.WorkspaceInvitationLink.password": HASHED,
    "dashboard.Dashboard.public_password": HASHED,
    "database.DataSyncSyncedProperty.key": NOT_A_SECRET,
    "database.ExportJob.public_view_token_hash": HASHED,
    "database.Token.key": LOOKED_UP,
    "database.View.public_view_password": HASHED,
    "integrations.CoreInboundEmailTriggerService.token": LOOKED_UP,
    "integrations.CoreResponseHeader.key": NOT_A_SECRET,
    "integrations.HTTPAuthIntegration.basic_password": NOT_A_SECRET,
    "integrations.HTTPFormData.key": NOT_A_SECRET,
    "integrations.HTTPHeader.key": NOT_A_SECRET,
    "integrations.HTTPQueryParam.key": NOT_A_SECRET,
}


def plain_text_columns() -> set[str]:
    return {
        f"{model._meta.label}.{field.name}"
        for model in apps.get_models()
        if model.__module__.startswith(
            ("baserow.", "baserow_premium.", "baserow_enterprise.")
        )
        for field in model._meta.local_concrete_fields
        if isinstance(field, (CharField, TextField, JSONField, BinaryField))
        and not isinstance(field, EncryptedTextField)
    }


def test_a_column_named_like_a_secret_is_encrypted_or_listed():
    named_like_a_secret = {
        column
        for column in plain_text_columns()
        if SECRET_NAME.search(column.rsplit(".", 1)[-1])
    }

    unlisted = named_like_a_secret - STILL_PLAIN_TEXT - NEVER_ENCRYPTED.keys()
    assert not unlisted, (
        "Store these with EncryptedTextField, or add them to NEVER_ENCRYPTED with "
        f"the reason. See docs/technical/encrypted-secrets.md: {sorted(unlisted)}"
    )


def test_the_listed_columns_exist_and_are_plain_text():
    listed = STILL_PLAIN_TEXT | NEVER_ENCRYPTED.keys()

    stale = listed - plain_text_columns()
    assert not stale, f"Remove these from the lists: {sorted(stale)}"
