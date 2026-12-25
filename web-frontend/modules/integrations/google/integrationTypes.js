import { OAuthAccountIntegrationType } from '@baserow/modules/integrations/oauthAccount/integrationTypes'
import googleImage from '@baserow/modules/integrations/google/assets/images/google.svg?url'
import { FF_GOOGLE_INTEGRATION } from '@baserow/modules/core/plugins/featureFlags'
import GoogleForm from '@baserow/modules/integrations/google/components/GoogleForm'

export class GoogleIntegrationType extends OAuthAccountIntegrationType {
  static getType() {
    return 'google'
  }
  isEnabled() {
    return this.app.$featureFlagIsEnabled(FF_GOOGLE_INTEGRATION)
  }
  /** Sheets write consent includes read access without an additional grant. */
  getMissingScopes(integration, service) {
    const scopes = [...(integration?.scopes || [])]
    if (scopes.includes('https://www.googleapis.com/auth/spreadsheets')) {
      scopes.push('https://www.googleapis.com/auth/spreadsheets.readonly')
    }
    return super.getMissingScopes({ ...integration, scopes }, service)
  }
  get providerName() {
    return 'Google'
  }
  get image() {
    return googleImage
  }
  get formComponent() {
    return GoogleForm
  }
  // Custom clients must be saved before the shared flow can use them.
  get createsItself() {
    return false
  }
  /**
   * With Baserow's client nothing has to be saved first: signing in creates
   * the integration, as for the other providers.
   *
   * @param {Object} values The values of the Google form.
   * @returns {boolean}
   */
  createsItselfWith(values) {
    return values?.client_mode === 'default'
  }
  getDefaultValues() {
    return { name: '', client_mode: 'custom', client_id: '' }
  }
  /**
   * Custom clients can sign in only after their credentials have been saved.
   * Installation clients use the shared provider configuration check instead.
   *
   * @returns {boolean} Whether the shared sign-in flow can use this client.
   */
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
}
