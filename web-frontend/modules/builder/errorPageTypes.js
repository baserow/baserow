import { ErrorPageType } from '@baserow/modules/core/errorPageTypes'
import PublicSiteErrorPage from '@baserow/modules/builder/components/PublicSiteErrorPage'

export class PublicSiteErrorPageType extends ErrorPageType {
  getComponent() {
    return PublicSiteErrorPage
  }

  isApplicable() {
    // The hostname of a published application or of the preview only has the
    // routes of an application, so the default error page, which links to
    // Baserow, can't be rendered there. This includes a URL that matches no
    // route, which has no route name.
    if (this.app.$isWebFrontendHostname === false) {
      return true
    }
    return (
      this.app.$router.currentRoute.value.name === 'application-builder-page' ||
      this.app.$router.currentRoute.value.name === 'application-builder-preview'
    )
  }

  static getType() {
    return 'publicSite'
  }

  getOrder() {
    return 10
  }
}
