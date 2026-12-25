import {
  ServiceType,
  DataSourceServiceTypeMixin,
  TriggerServiceTypeMixin,
  WorkflowActionServiceTypeMixin,
} from '@baserow/modules/core/serviceTypes'
import GoogleDriveServiceForm from '@baserow/modules/integrations/google/components/GoogleDriveServiceForm'

class DriveServiceType extends ServiceType {
  get integrationType() {
    return this.app.$registry.get('integration', 'google')
  }

  get name() {
    return this.app.$i18n.t(
      `googleDrive.${this.getType().slice('google_drive_'.length)}`
    )
  }

  get description() {
    return this.app.$i18n.t(
      this.isTrigger ? 'googleDrive.triggerHelp' : 'googleDrive.description'
    )
  }

  get icon() {
    return 'iconoir-folder'
  }

  get formComponent() {
    return GoogleDriveServiceForm
  }

  isDeactivatedReason() {
    return this.integrationType.isEnabled()
      ? null
      : this.app.$i18n.t('googleIntegration.featureDisabled')
  }

  get requiredScope() {
    if (this.isTrigger || this.isDataSource) return 'drive.metadata.readonly'
    return 'drive.file'
  }

  get requiredFields() {
    if (this.isTrigger) return []
    if (this.fields.includes('file_id')) return ['file_id']
    if (this.fields.includes('file')) return ['file']
    return this.fields.includes('name') ? ['name'] : []
  }

  /** Unsaved database actions have no server-provided scopes yet. */
  missingScope(integration, service) {
    return (
      this.integrationType.getMissingScopes(integration, {
        required_scopes: service?.required_scopes ?? [
          `https://www.googleapis.com/auth/${this.requiredScope}`,
        ],
      }).length > 0
    )
  }

  /** Validate only fields present in the editor. Public configurations omit formulas. */
  getErrorMessage(args) {
    const { service, application } = args
    if (!service) return null
    const error = this.isDeactivatedReason() || super.getErrorMessage(args)
    if (error) return error
    if (!service.integration_id)
      return this.app.$i18n.t('googleDrive.integrationRequired')
    for (const field of this.requiredFields) {
      if (field in service && !service[field]?.formula)
        return this.app.$i18n.t('googleDrive.required', {
          field: this.app.$i18n.t(`googleDrive.${field}`),
        })
    }
    if (application) {
      const integration = this.app.$store.getters[
        'integration/getIntegrationById'
      ](application, service.integration_id)
      if (integration && this.missingScope(integration, service))
        return this.app.$i18n.t('googleDrive.permissionRequired')
    }
    return null
  }

  /** Button formulas need a schema before the service is saved. */
  getDataSchema(service) {
    if (service?.schema) return service.schema
    const fields = [
      'id',
      'name',
      'mimeType',
      'webViewLink',
      'createdTime',
      'modifiedTime',
      'version',
      'driveId',
    ]
    if (this.requiredScope === 'drive.readonly')
      fields.push('content', 'contentType')
    const schema = {
      type: 'object',
      properties: {
        ...Object.fromEntries(
          fields.map((key) => [key, { type: 'string', title: key }])
        ),
        parents: { type: 'array', items: { type: 'string' }, title: 'parents' },
        trashed: { type: 'boolean', title: 'trashed' },
      },
    }
    return this.returnsList(service) ? { type: 'array', items: schema } : schema
  }
}

class DriveReadServiceType extends DataSourceServiceTypeMixin(
  WorkflowActionServiceTypeMixin(DriveServiceType)
) {
  get hiddenInDataSourcePicker() {
    return !this.integrationType.isEnabled()
  }

  getRecordName(service, record) {
    return record.name
  }
  getIdProperty() {
    return 'id'
  }
  getRecordIdDataType() {
    return 'string'
  }
  parseRecordId(id) {
    return String(id)
  }
  getResult(service, data) {
    return this.returnsList(service) ? data.results : data
  }
}

export class GoogleDriveTriggerServiceType extends TriggerServiceTypeMixin(
  DriveServiceType
) {
  get fixedMimeType() {
    return ''
  }
  get fields() {
    return [
      'drive_id',
      'folder_id',
      this.fixedMimeType ? 'file_id' : 'mime_type',
    ]
  }
  canBeImmediatelyDispatched() {
    return true
  }
}

export class GoogleDriveListFilesServiceType extends DriveReadServiceType {
  static getType() {
    return 'google_drive_list_files'
  }
  get fields() {
    return ['folder_id', 'drive_id', 'mime_type', 'search', 'page_token']
  }
  returnsList() {
    return true
  }
  getMaxResultLimit() {
    return 100
  }
}

export class GoogleDriveGetFileServiceType extends DriveReadServiceType {
  static getType() {
    return 'google_drive_get_file'
  }
  get fields() {
    return ['file_id']
  }
}

export class GoogleDriveDownloadFileServiceType extends DriveReadServiceType {
  static getType() {
    return 'google_drive_download_file'
  }
  get fields() {
    return ['file_id']
  }
  get requiredScope() {
    return 'drive.readonly'
  }
}

export class GoogleDriveExportFileServiceType extends DriveReadServiceType {
  static getType() {
    return 'google_drive_export_file'
  }
  get fields() {
    return ['file_id']
  }
  get requiredScope() {
    return 'drive.readonly'
  }
}

export class GoogleDriveUploadFileServiceType extends WorkflowActionServiceTypeMixin(
  DriveServiceType
) {
  static getType() {
    return 'google_drive_upload_file'
  }
  get fields() {
    return ['file', 'name', 'folder_id']
  }
}

export class GoogleDriveCopyFileServiceType extends WorkflowActionServiceTypeMixin(
  DriveServiceType
) {
  static getType() {
    return 'google_drive_copy_file'
  }
  get fields() {
    return ['file_id', 'name', 'folder_id']
  }
}

export class GoogleDriveCreateFolderServiceType extends WorkflowActionServiceTypeMixin(
  DriveServiceType
) {
  static getType() {
    return 'google_drive_create_folder'
  }
  get fields() {
    return ['name', 'folder_id']
  }
}

export class GoogleDriveNewFileServiceType extends GoogleDriveTriggerServiceType {
  static getType() {
    return 'google_drive_new_file'
  }
}

export class GoogleDriveUpdatedFileServiceType extends GoogleDriveTriggerServiceType {
  static getType() {
    return 'google_drive_updated_file'
  }
}
