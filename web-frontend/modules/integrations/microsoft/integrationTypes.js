import { lazyComponent } from '@baserow/modules/core/utils/lazyComponent'
import { OAuthAccountIntegrationType } from '@baserow/modules/integrations/oauthAccount/integrationTypes'
import microsoftImage from '@baserow/modules/integrations/microsoft/assets/images/microsoft.svg?url'
import { FF_MICROSOFT_INTEGRATION } from '@baserow/modules/core/plugins/featureFlags'

const MicrosoftIntegrationForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.integrationTypesMicrosoftIntegrationForm
  )
)

/**
 * A Microsoft account, connected by signing in with Microsoft. Services act as
 * that account.
 */
export class MicrosoftIntegrationType extends OAuthAccountIntegrationType {
  static getType() {
    return 'microsoft'
  }

  get providerName() {
    return 'Microsoft'
  }

  get image() {
    return microsoftImage
  }

  get iconColor() {
    return 'darker-cyan'
  }

  get formComponent() {
    return MicrosoftIntegrationForm
  }

  get createsItself() {
    return false
  }

  createsItselfWith(values) {
    return values?.client_mode === 'default'
  }

  getDefaultValues() {
    return { name: '', client_mode: 'custom', client_id: '' }
  }

  canSignIn(config, integration) {
    if (!this.isEnabled()) return false
    return integration?.client_mode === 'custom'
      ? Boolean(
          integration.id &&
          integration.client_id &&
          integration.has_client_secret
        )
      : super.canSignIn(config, integration)
  }

  getOrder() {
    return 11
  }

  isEnabled() {
    return this.app.$featureFlagIsEnabled(FF_MICROSOFT_INTEGRATION)
  }
}
