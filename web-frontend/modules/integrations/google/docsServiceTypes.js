import { GoogleDriveTriggerServiceType } from '@baserow/modules/integrations/google/driveServiceTypes'
import {
  ServiceType,
  DataSourceServiceTypeMixin,
  WorkflowActionServiceTypeMixin,
} from '@baserow/modules/core/serviceTypes'
import GoogleDocsServiceForm from '@baserow/modules/integrations/google/components/GoogleDocsServiceForm'

class GoogleDocsServiceType extends ServiceType {
  isDeactivatedReason() {
    return this.integrationType.isEnabled()
      ? null
      : this.app.$i18n.t('googleIntegration.featureDisabled')
  }
  get name() {
    return this.app.$i18n.t(`googleDocs.${this.getType()}`)
  }
  get description() {
    return this.app.$i18n.t(`googleDocs.${this.getType()}Help`)
  }
  get icon() {
    return 'iconoir-page'
  }
  get integrationType() {
    return this.app.$registry.get('integration', 'google')
  }
  get formComponent() {
    return GoogleDocsServiceForm
  }
  getDataSchema(service) {
    return service?.schema
  }
  isRequired(field) {
    return !['tab_id', 'replacement', 'variables'].includes(field)
  }
  /** Button drafts can request consent before the server provides required_scopes. */
  missingScope(integration, service) {
    const required = service?.required_scopes ?? [
      'https://www.googleapis.com/auth/' + this.scope,
    ]
    return (
      this.integrationType.getMissingScopes(integration, {
        required_scopes: required,
      }).length > 0
    )
  }
  get scope() {
    return 'documents'
  }
  /** Published applications omit the private formula fields. */
  getErrorMessage(args) {
    const { service, application } = args
    if (!service) return null
    const disabled = this.isDeactivatedReason()
    if (disabled) return disabled
    if (!service.integration_id)
      return this.app.$i18n.t('googleGmail.integrationRequired')
    const error = super.getErrorMessage(args)
    if (error) return error
    if (application) {
      const account = this.app.$store.getters['integration/getIntegrationById'](
        application,
        service.integration_id
      )
      if (this.missingScope(account, service))
        return this.app.$i18n.t('googleDocs.consentRequired')
    }
    const missing = this.formulaFields.find(
      (field) =>
        this.isRequired(field) && field in service && !service[field]?.formula
    )
    return missing
      ? this.app.$i18n.t('googleDocs.required', {
          field: this.app.$i18n.t('googleDocs.' + missing),
        })
      : null
  }
}

export class GoogleDocsCreateDocumentServiceType extends WorkflowActionServiceTypeMixin(
  GoogleDocsServiceType
) {
  static getType() {
    return 'google_docs_create_document'
  }
  get scope() {
    return 'drive.file'
  }
  get formulaFields() {
    return ['title']
  }
}

export class GoogleDocsReadDocumentServiceType extends DataSourceServiceTypeMixin(
  WorkflowActionServiceTypeMixin(GoogleDocsServiceType)
) {
  static getType() {
    return 'google_docs_read_document'
  }
  get scope() {
    return 'documents.readonly'
  }
  get formulaFields() {
    return ['document_id']
  }
  get canBeTested() {
    return true
  }
  get hiddenInDataSourcePicker() {
    return !this.integrationType.isEnabled()
  }
  getResult(service, data) {
    return data
  }
}

export class GoogleDocsAppendTextServiceType extends WorkflowActionServiceTypeMixin(
  GoogleDocsServiceType
) {
  static getType() {
    return 'google_docs_append_text'
  }
  get formulaFields() {
    return ['document_id', 'tab_id', 'text']
  }
}

export class GoogleDocsReplaceTextServiceType extends WorkflowActionServiceTypeMixin(
  GoogleDocsServiceType
) {
  static getType() {
    return 'google_docs_replace_text'
  }
  get formulaFields() {
    return ['document_id', 'tab_id', 'search_text', 'replacement']
  }
}

export class GoogleDocsCreateFromTemplateServiceType extends WorkflowActionServiceTypeMixin(
  GoogleDocsServiceType
) {
  static getType() {
    return 'google_docs_create_from_template'
  }
  get scope() {
    return 'drive.file'
  }
  get formulaFields() {
    return ['template_id', 'title', 'variables']
  }
}

class GoogleDocsTriggerServiceType extends GoogleDriveTriggerServiceType {
  get name() {
    return this.app.$i18n.t('googleDocs.' + this.getType())
  }
  get description() {
    return this.app.$i18n.t('googleDocs.triggerHelp')
  }
  get icon() {
    return 'iconoir-page'
  }
  get fixedMimeType() {
    return 'application/vnd.google-apps.document'
  }
}

export class GoogleDocsDocumentCreatedTriggerServiceType extends GoogleDocsTriggerServiceType {
  static getType() {
    return 'google_docs_document_created'
  }
}

export class GoogleDocsDocumentUpdatedTriggerServiceType extends GoogleDocsTriggerServiceType {
  static getType() {
    return 'google_docs_document_updated'
  }
}
