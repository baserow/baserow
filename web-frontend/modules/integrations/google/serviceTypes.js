import {
  ServiceType,
  WorkflowActionServiceTypeMixin,
} from '@baserow/modules/core/serviceTypes'
import gmailImage from '@baserow/modules/integrations/google/assets/images/gmail.svg?url'
import GoogleGmailSendEmailServiceForm from '@baserow/modules/integrations/google/components/GoogleGmailSendEmailServiceForm'

export class GoogleGmailSendEmailServiceType extends WorkflowActionServiceTypeMixin(
  ServiceType
) {
  static getType() {
    return 'google_gmail_send_email'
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
   * Account consent and resolved recipient validity are checked when dispatching.
   *
   * @returns {string|null} The configuration error, or no error for an empty editor.
   */
  getErrorMessage({ service }) {
    if (!service) return null
    if (!service.integration_id)
      return this.app.$i18n.t('googleGmail.integrationRequired')
    if (service.to_emails !== undefined && !service.to_emails?.formula?.length)
      return this.app.$i18n.t('googleGmail.recipientRequired')
    return super.getErrorMessage({ service })
  }
}
