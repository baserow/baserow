import { IntegrationType } from '@baserow/modules/core/integrationTypes'
import PostgreSQLForm from '@baserow/modules/integrations/postgresql/components/integrations/PostgreSQLForm'
import postgresqlImage from '@baserow/modules/integrations/postgresql/assets/images/postgresql.svg?url'

export class PostgreSQLIntegrationType extends IntegrationType {
  static getType() {
    return 'postgresql'
  }

  get name() {
    return this.app.$i18n.t('integrationType.postgresql')
  }

  get image() {
    return postgresqlImage
  }

  get iconClass() {
    return 'iconoir-database'
  }

  get iconColor() {
    return 'muted-blue'
  }

  getSummary(integration) {
    return this.app.$i18n.t('postgresqlIntegrationType.summary', {
      username: integration.username,
      host: integration.host,
      port: integration.port,
      database: integration.database,
    })
  }

  getErrorMessage(integration) {
    if (!integration.host) {
      return this.app.$i18n.t('postgresqlIntegrationType.errorNoHost')
    }
    return super.getErrorMessage(integration)
  }

  get formComponent() {
    return PostgreSQLForm
  }

  getDefaultValues() {
    // No `password`: the form starts it at null to mean "untouched", and a
    // default here would overwrite that sentinel on the create path.
    return {
      host: '',
      port: 5432,
      database: '',
      username: '',
      sslmode: 'prefer',
    }
  }

  getOrder() {
    return 30
  }
}
