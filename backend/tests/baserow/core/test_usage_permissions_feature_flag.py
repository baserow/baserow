"""Instance-wide rollout controls independent of identity/integration consumers."""

from django.urls import reverse

import pytest

from baserow.core.exceptions import FeatureDisabledException
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.registries import plugin_registry
from baserow.core.usage_permissions.handler import UsagePermissions


@pytest.mark.django_db
@pytest.mark.parametrize("enabled", [False, True])
def test_usage_permissions_instance_flag_controls_validation_and_enforcement(
    data_fixture, settings, enabled
):
    settings.FEATURE_FLAGS = [FF_USAGE_PERMISSIONS] if enabled else []
    admin = data_fixture.create_user()
    member = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=admin, members=[member])
    policy = [{"subject_type": "auth.User", "subject_id": admin.id}]
    assert UsagePermissions.allows(policy, member, workspace) is not enabled
    assert UsagePermissions.allows(policy, admin, workspace)
    if enabled:
        UsagePermissions.validate(policy, workspace)
    else:
        with pytest.raises(FeatureDisabledException):
            UsagePermissions.validate(policy, workspace)
    UsagePermissions.validate(None, workspace)
    UsagePermissions.validate([], workspace)


@pytest.mark.django_db
@pytest.mark.parametrize("enabled", [False, True])
def test_delegate_endpoint_uses_instance_flag(
    api_client, data_fixture, settings, enabled
):
    settings.FEATURE_FLAGS = [FF_USAGE_PERMISSIONS] if enabled else []
    admin, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=admin)
    response = api_client.get(
        reverse(
            "api:workspaces:usage_permissions_subjects",
            kwargs={"workspace_id": workspace.id},
        ),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == (200 if enabled else 403)
    if not enabled:
        assert response.json()["error"] == "ERROR_FEATURE_DISABLED"


@pytest.mark.django_db
def test_user_flag_cannot_enable_shared_policy_feature(data_fixture, settings, mocker):
    settings.FEATURE_FLAGS = []
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    plugin = next(iter(plugin_registry.registry.values()))
    mocker.patch.object(
        plugin, "get_user_feature_flags", return_value={FF_USAGE_PERMISSIONS}
    )
    assert feature_flag_is_enabled(FF_USAGE_PERMISSIONS, user)
    assert not feature_flag_is_enabled(FF_USAGE_PERMISSIONS)
    with pytest.raises(FeatureDisabledException):
        UsagePermissions.validate(
            [{"subject_type": "auth.User", "subject_id": user.id}], workspace
        )
