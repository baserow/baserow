import { lazyComponent } from '@baserow/modules/core/utils/lazyComponent'
import { IntegrationType } from '@baserow/modules/core/integrationTypes'

// Editor controls load together, independently of the published runtime.
const SMTPForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.integrationTypesSMTPForm
  )
)

const HTTPAuthForm = lazyComponent(() =>
  import('@baserow/modules/integrations/components/authoringBundle').then(
    (bundle) => bundle.integrationTypesHTTPAuthForm
  )
)

export class SMTPIntegrationType extends IntegrationType {
  static getType() {
    return 'smtp'
  }

  get name() {
    return this.app.$i18n.t('integrationType.smtp')
  }

  get iconClass() {
    return 'iconoir-send-mail'
  }

  get iconColor() {
    return 'muted-red'
  }

  getSummary(integration) {
    return this.app.$i18n.t('smtpIntegrationType.smtpSummary', {
      host: integration.host,
      port: integration.port,
    })
  }

  getErrorMessage(integration) {
    if (!integration.host) {
      return this.app.$i18n.t('smtpIntegrationType.errorNoHost')
    }
    return super.getErrorMessage(integration)
  }

  get formComponent() {
    return SMTPForm
  }

  getDefaultValues() {
    // No `password`: the form starts it at null to mean "untouched", and a
    // default here would overwrite that sentinel on the create path.
    return {
      host: '',
      port: 587,
      use_tls: true,
      use_ssl: false,
      username: '',
    }
  }

  getOrder() {
    return 20
  }
}

/**
 * Keeps the key of an API for the HTTP request action and the HTTP data source.
 * The key is write-only: the server adds it when the request is sent, and only
 * to the base URL.
 */
export class HTTPAuthIntegrationType extends IntegrationType {
  static getType() {
    return 'http_auth'
  }

  get name() {
    return this.app.$i18n.t('integrationType.httpAuth')
  }

  get iconClass() {
    return 'iconoir-key-alt'
  }

  get iconColor() {
    return 'muted-yellow'
  }

  getSummary(integration) {
    return integration.base_url || ''
  }

  getErrorMessage(integration) {
    if (!integration.base_url) {
      return this.app.$i18n.t('httpAuthIntegrationType.errorNoBaseUrl')
    }
    if (!integration.has_key) {
      return this.app.$i18n.t('httpAuthIntegrationType.errorNoKey')
    }
    return super.getErrorMessage(integration)
  }

  get formComponent() {
    return HTTPAuthForm
  }

  getDefaultValues() {
    // No `key`: the form starts it at null to mean "untouched".
    return {
      base_url: '',
      auth_type: 'bearer',
      scheme: 'Bearer',
      key_name: '',
      username: '',
      key_as_username: false,
      basic_password: '',
    }
  }

  /**
   * Where the key goes in a request, without the key itself, for the locked
   * row the request forms show.
   *
   * @param {object} integration The HTTP authentication integration.
   * @returns {object} `in` is `header` or `query`, `name` the header or query
   *  parameter, `prefix` the text before the key, and `label` what the key
   *  stands for.
   */
  getPlacement(integration) {
    const { $i18n } = this.app
    switch (integration.auth_type) {
      case 'header':
        return {
          in: 'header',
          name: integration.key_name,
          prefix: '',
          label: $i18n.t('httpAuthForm.keyLabel'),
        }
      case 'query':
        return {
          in: 'query',
          name: integration.key_name,
          prefix: '',
          label: $i18n.t('httpAuthForm.keyLabel'),
        }
      case 'basic':
        return {
          in: 'header',
          name: 'Authorization',
          prefix: 'Basic',
          label: $i18n.t('httpAuthForm.basicCredentialsLabel'),
        }
      default:
        return {
          in: 'header',
          name: 'Authorization',
          // `Bearer`, `Token` or another scheme, or none: the key alone.
          prefix: integration.scheme ?? 'Bearer',
          label: $i18n.t('httpAuthForm.keyLabel'),
        }
    }
  }

  getOrder() {
    return 25
  }
}
