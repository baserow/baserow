from baserow.core.app_auth_providers.models import AppAuthProvider
from baserow.core.fields import EncryptedTextField
from baserow_enterprise.sso.oauth2.models import OpenIdConnectAuthProviderModelMixin


class OpenIdConnectAppAuthProviderModel(
    OpenIdConnectAuthProviderModelMixin, AppAuthProvider
):
    secret = EncryptedTextField(
        context="baserow_enterprise.openidconnectappauthprovidermodel.secret",
        was_plain_text=True,
        max_length=191,
        help_text="API secret, client secret, or consumer secret",
    )
