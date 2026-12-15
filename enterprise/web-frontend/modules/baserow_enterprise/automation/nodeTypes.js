import {
  LocalBaserowNodeType,
  NodeType,
} from '@baserow/modules/automation/nodeTypes'
import {
  ActionNodeTypeMixin,
  TriggerNodeTypeMixin,
} from '@baserow/modules/automation/nodeTypeMixins'
import {
  CoreCodeServiceType,
  CoreXLSFileReaderServiceType,
} from '@baserow_enterprise/integrations/core/serviceTypes'
import {
  LocalBaserowSemanticSearchServiceType,
  LocalBaserowRowCommentPostedTriggerServiceType,
} from '@baserow_enterprise/integrations/localBaserow/serviceTypes'
import { MicrosoftTeamsWriteMessageServiceType } from '@baserow_enterprise/integrations/microsoftTeams/serviceTypes'

export class CoreCodeActionNodeType extends ActionNodeTypeMixin(NodeType) {
  static getType() {
    return 'code'
  }

  isInError(context) {
    return (
      Boolean(context.workflow?.untrusted_content) || super.isInError(context)
    )
  }

  getErrorMessage(context) {
    if (context.workflow?.untrusted_content) {
      return this.app.$i18n.t('automationHeader.untrustedContentWarning')
    }
    return super.getErrorMessage(context)
  }

  getOrder() {
    return 6.4
  }

  get name() {
    return this.app.$i18n.t('nodeType.codeLabel')
  }

  get serviceType() {
    return this.app.$registry.get('service', CoreCodeServiceType.getType())
  }
}

export class CoreXLSFileReaderActionNodeType extends ActionNodeTypeMixin(
  NodeType
) {
  static getType() {
    return 'xls_file_reader'
  }

  getOrder() {
    return 10
  }

  get name() {
    return this.app.$i18n.t('nodeType.xlsFileReaderLabel')
  }

  get dataType() {
    return 'array'
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      CoreXLSFileReaderServiceType.getType()
    )
  }
}

export class LocalBaserowSemanticSearchActionNodeType extends ActionNodeTypeMixin(
  LocalBaserowNodeType
) {
  static getType() {
    return 'local_baserow_semantic_search'
  }

  getOrder() {
    return 5.5
  }

  get labelTemplateName() {
    return 'nodeType.localBaserowSemanticSearchLabel'
  }

  get dataType() {
    return 'array'
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowSemanticSearchServiceType.getType()
    )
  }
}

export class LocalBaserowRowCommentPostedTriggerNodeType extends TriggerNodeTypeMixin(
  LocalBaserowNodeType
) {
  static getType() {
    return LocalBaserowRowCommentPostedTriggerServiceType.getType()
  }

  getOrder() {
    return 3.75
  }

  get labelTemplateName() {
    return this.serviceType.defaultNameTemplate
  }

  get serviceType() {
    return this.app.$registry.get('service', this.getType())
  }
}

export class MicrosoftTeamsWriteMessageActionNodeType extends ActionNodeTypeMixin(
  NodeType
) {
  static getType() {
    return 'microsoft_teams_write_message'
  }

  getOrder() {
    return 91
  }

  /**
   * Not offered while the Microsoft integration it needs is hidden, e.g. by
   * its feature flag.
   */
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }

  // Show the Teams logo (the service's image) instead of an icon.
  get iconClass() {
    return null
  }

  get name() {
    return this.app.$i18n.t('nodeType.microsoftTeamsWriteMessageName')
  }

  getDefaultLabel({ node }) {
    const label = node?.service?.destination_label
    return label
      ? this.app.$i18n.t('nodeType.microsoftTeamsWriteMessageLabel', {
          destination: label,
        })
      : this.name
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      MicrosoftTeamsWriteMessageServiceType.getType()
    )
  }
}
