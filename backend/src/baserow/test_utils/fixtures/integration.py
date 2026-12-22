from baserow.contrib.integrations.core.models import (
    HTTPAuthIntegration,
    SMTPIntegration,
)
from baserow.contrib.integrations.local_baserow.models import LocalBaserowIntegration
from baserow.contrib.integrations.mcp.models import MCPServerIntegration
from baserow.contrib.integrations.microsoft.models import MicrosoftIntegration
from baserow.contrib.integrations.slack.models import SlackBotIntegration
from baserow.core.integrations.models import IntegrationEditPermissions
from baserow.core.integrations.registries import integration_type_registry
from baserow.core.integrations.usage_permissions import (
    IntegrationUsagePermissionsHandler,
)


class IntegrationFixtures:
    def create_local_baserow_integration(self, **kwargs):
        authorized_identity = kwargs.pop("authorized_identity", None)
        authorized_user = kwargs.pop("authorized_user", None)
        if authorized_identity is not None:
            kwargs["authorized_subject_type"] = "auth.User"
            kwargs["authorized_subject_id"] = authorized_identity.id
        else:
            if authorized_user is None:
                if not kwargs.get("user", None):
                    kwargs["user"] = self.create_user()

                authorized_user = kwargs["user"]
            kwargs["authorized_subject_type"] = "auth.User"
            kwargs["authorized_subject_id"] = authorized_user.id

        integration = self.create_integration(LocalBaserowIntegration, **kwargs)
        return integration

    def create_smtp_integration(self, **kwargs):
        if "host" not in kwargs:
            kwargs["host"] = "smtp.example.com"
        if "port" not in kwargs:
            kwargs["port"] = 587
        if "use_tls" not in kwargs:
            kwargs["use_tls"] = True

        integration = self.create_integration(SMTPIntegration, **kwargs)
        return integration

    def create_http_auth_integration(self, **kwargs):
        kwargs.setdefault("base_url", "https://api.example.com/v1")
        kwargs.setdefault("auth_type", "bearer")
        kwargs.setdefault("key", "secret-key")  # nosec B105
        return self.create_integration(HTTPAuthIntegration, **kwargs)

    def create_slack_bot_integration(self, **kwargs):
        if "token" not in kwargs:
            kwargs["token"] = "xoxb-test-token"  # nosec B105

        integration = self.create_integration(SlackBotIntegration, **kwargs)
        return integration

    def create_mcp_server_integration(self, **kwargs):
        kwargs.setdefault("name", "Docs")
        kwargs.setdefault("url", "https://mcp.example.com/mcp")
        if "application" not in kwargs:
            kwargs["application"] = self.create_agent_application(
                user=kwargs.pop("user", None)
            )
        return self.create_integration(MCPServerIntegration, **kwargs)

    def create_microsoft_integration(self, connected=True, **kwargs):
        """
        A Microsoft integration. Connected, it has an account, tokens valid for
        an hour and the base scopes, unless given.
        """

        from datetime import timedelta

        from django.utils import timezone

        kwargs.setdefault("name", "Microsoft")
        if connected:
            kwargs.setdefault("account_id", "00000000-0000-0000-0000-00000000a11c")
            kwargs.setdefault("tenant_id", "11111111-1111-1111-1111-111111111111")
            kwargs.setdefault("account_email", "alice@contoso.com")
            kwargs.setdefault("account_name", "Alice")
            kwargs.setdefault("scopes", ["openid", "profile", "email", "User.Read"])
            kwargs.setdefault("access_token", "access-token")  # nosec B105
            kwargs.setdefault("refresh_token", "refresh-token")  # nosec B105
            kwargs.setdefault("expires_at", timezone.now() + timedelta(hours=1))
            kwargs.setdefault("connected_at", timezone.now())
        return self.create_integration(MicrosoftIntegration, **kwargs)

    def create_integration_with_first_type(self, **kwargs):
        first_type = list(integration_type_registry.get_all())[0]
        return self.create_integration(first_type.model_class, **kwargs)

    def create_integration(self, model_class, user=None, application=None, **kwargs):
        if not application:
            if user is None:
                user = self.create_user()

            application_args = kwargs.pop("application_args", {})
            application = self.create_builder_application(user=user, **application_args)

        if "order" not in kwargs:
            kwargs["order"] = model_class.get_last_order(application)

        policy = kwargs.pop("usage_permissions", None)
        editors = kwargs.pop("edit_permissions", None)
        integration = model_class.objects.create(application=application, **kwargs)
        if editors is not None:
            IntegrationEditPermissions.objects.set_for(integration, editors)
        if policy is not None:
            IntegrationUsagePermissionsHandler.set(integration, policy)
        return integration
