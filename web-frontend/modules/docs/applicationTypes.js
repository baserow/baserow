import { ApplicationType } from '@baserow/modules/core/applicationTypes'
import { DEVELOPMENT_STAGES } from '@baserow/modules/core/constants'
import { FF_DOCS } from '@baserow/modules/core/plugins/featureFlags'
// Only the generic application actions, nothing dashboard specific.
import ApplicationContext from '@baserow/modules/dashboard/components/application/ApplicationContext'
import DocsForm from '@baserow/modules/docs/components/form/DocsForm'
import SidebarComponentDocs from '@baserow/modules/docs/components/SidebarComponentDocs'

export class DocsApplicationType extends ApplicationType {
  static getType() {
    return 'docs'
  }

  getIconClass() {
    return 'iconoir-page'
  }

  getIconColor() {
    return 'blue'
  }

  getName() {
    return this.app.$i18n.t('applicationType.docs')
  }

  getNamePlural() {
    return this.app.$i18n.t('applicationType.docsPlural')
  }

  getViewLabel() {
    return this.app.$i18n.t('applicationType.viewDocs')
  }

  getDescription() {
    return this.app.$i18n.t('applicationType.docsDesc')
  }

  getDefaultName() {
    return this.app.$i18n.t('applicationType.docsDefaultName')
  }

  get developmentStage() {
    return DEVELOPMENT_STAGES.ALPHA
  }

  supportsTrash() {
    return false
  }

  getApplicationContextComponent() {
    return ApplicationContext
  }

  getApplicationFormComponent() {
    return DocsForm
  }

  getSidebarComponent() {
    return SidebarComponentDocs
  }

  populate(application) {
    const values = super.populate(application)
    values.pages = values.pages || []
    return values
  }

  isVisible() {
    return this.app.$featureFlagIsEnabled(FF_DOCS)
  }

  canBeCreated() {
    return this.app.$featureFlagIsEnabled(FF_DOCS)
  }

  delete(application, { $router }) {
    if (application._.selected) {
      $router.push({
        name: 'workspace',
        params: { workspaceId: application.workspace.id },
      })
    }
  }

  async select(application, { $router }) {
    const [page] = [...application.pages].sort((a, b) => a.order - b.order)
    if (!page) {
      return
    }
    try {
      await $router.push({
        name: 'docs-page',
        params: { docsId: application.id, pageId: page.id },
      })
    } catch (error) {
      if (error.name !== 'NavigationDuplicated') {
        throw error
      }
    }
  }

  getOrder() {
    return 90
  }
}
