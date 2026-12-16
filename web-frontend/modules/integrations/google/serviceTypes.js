import { lazyComponent } from '@baserow/modules/core/utils/lazyComponent'
import {
  ServiceType,
  WorkflowActionServiceTypeMixin,
} from '@baserow/modules/core/serviceTypes'
import gmailImage from '@baserow/modules/integrations/google/assets/images/gmail.svg?url'

const GoogleGmailSendEmailServiceForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.serviceTypesGoogleGmailSendEmailServiceForm
  )
)

export class GoogleGmailSendEmailServiceType extends WorkflowActionServiceTypeMixin(
  ServiceType
) {
  static getType() {
    return 'google_gmail_send_email'
  }
  isDeactivatedReason() {
    return this.integrationType.isEnabled()
      ? null
      : this.app.$i18n.t('googleIntegration.featureDisabled')
  }
  get name() {
    return this.app.$i18n.t('googleGmail.name')
  }
  get description() {
    return this.app.$i18n.t('googleGmail.description')
  }
  get icon() {
    return 'iconoir-mail'
  }
  get image() {
    return gmailImage
  }
  get integrationType() {
    return this.app.$registry.get('integration', 'google')
  }
  get formComponent() {
    return GoogleGmailSendEmailServiceForm
  }
  getDataSchema(service) {
    return service.schema
  }
  /**
   * Validate the editor configuration before the shared service checks run.
   * Published services omit recipient formulas; only editor values are checked.
   * The shared checks (deactivated type, disconnected account) come before a
   * connected account that hasn't allowed Gmail yet. That permission is only
   * known when the service carries its `required_scopes`, so published
   * services skip it. The backend checks consent and resolved recipients
   * again when dispatching.
   *
   * @param {Object} args The service and its context.
   * @param {Object} args.service The service being validated.
   * @param {Object} [args.application] The application holding the integration,
   *   needed to report the integration's own error and missing permission.
   * @param {Object} [args.workspace] The workspace, to report a deactivated type.
   * @returns {string|null} The configuration error, or no error for an empty editor.
   */
  getErrorMessage(args) {
    const { service, application } = args
    if (!service) return null
    const disabledReason = this.isDeactivatedReason()
    if (disabledReason) return disabledReason
    if (!service.integration_id)
      return this.app.$i18n.t('googleGmail.integrationRequired')
    if (service.to_emails !== undefined && !service.to_emails?.formula?.length)
      return this.app.$i18n.t('googleGmail.recipientRequired')
    const sharedError = super.getErrorMessage(args)
    if (sharedError) return sharedError
    if (application) {
      const integration = this.app.$store.getters[
        'integration/getIntegrationById'
      ](application, service.integration_id)
      if (
        integration &&
        this.integrationType.getMissingScopes(integration, service).length > 0
      )
        return this.app.$i18n.t('googleGmail.permissionRequired')
    }
    return null
  }
}
