import pytest


@pytest.mark.once_per_day_in_ci
def test_0148_keeps_existing_owners_default_open_and_reverses_without_deleting_them(
    migrator, teardown_table_metadata
):
    before = migrator.migrate([("core", "0147_job_action_source")])
    User = before.apps.get_model("auth", "User")
    UserProfile = before.apps.get_model("core", "UserProfile")
    Workspace = before.apps.get_model("core", "Workspace")
    Application = before.apps.get_model("core", "Application")
    Integration = before.apps.get_model("core", "Integration")
    ContentType = before.apps.get_model("contenttypes", "ContentType")
    identity = User.objects.create(username="migration-identity")
    UserProfile.objects.create(
        user=identity,
        user_type="identity",
        timezone="UTC",
        email_notification_frequency="never",
    )
    workspace = Workspace.objects.create(name="Existing workspace")
    application = Application.objects.create(
        workspace=workspace,
        name="Existing application",
        order=1,
        content_type=ContentType.objects.get_or_create(
            app_label="core", model="application"
        )[0],
    )
    integration = Integration.objects.create(
        application=application,
        name="Existing integration",
        order=1,
        content_type=ContentType.objects.get_or_create(
            app_label="core", model="integration"
        )[0],
    )
    after = migrator.migrate([("core", "0148_usage_permissions")])
    IdentityPolicy = after.apps.get_model("core", "IdentityUsagePermissions")
    IntegrationPolicy = after.apps.get_model("core", "IntegrationUsagePermissions")
    # Absence means Everyone: adding policy tables cannot restrict existing owners.
    assert not IdentityPolicy.objects.filter(identity_id=identity.id).exists()
    assert not IntegrationPolicy.objects.filter(integration_id=integration.id).exists()
    IdentityPolicy.objects.create(identity_id=identity.id, subjects=[])
    IntegrationPolicy.objects.create(integration_id=integration.id, subjects=[])
    restored = migrator.migrate([("core", "0147_job_action_source")])
    assert (
        restored.apps.get_model("auth", "User").objects.filter(id=identity.id).exists()
    )
    assert (
        restored.apps.get_model("core", "Integration")
        .objects.filter(id=integration.id)
        .exists()
    )
