import { PublicSiteErrorPageType } from '@baserow/modules/builder/errorPageTypes'

describe('PublicSiteErrorPageType', () => {
  const createType = ({ isWebFrontendHostname, routeName }) =>
    new PublicSiteErrorPageType({
      app: {
        $isWebFrontendHostname: isWebFrontendHostname,
        $router: { currentRoute: { value: { name: routeName } } },
      },
    })

  test('is applicable on the hostname of a published application or the preview', () => {
    expect(
      createType({
        isWebFrontendHostname: false,
        routeName: undefined,
      }).isApplicable()
    ).toBe(true)
    expect(
      createType({
        isWebFrontendHostname: false,
        routeName: 'application-builder-page',
      }).isApplicable()
    ).toBe(true)
  })

  test('is applicable on the Baserow hostname for the pages of an application', () => {
    expect(
      createType({
        isWebFrontendHostname: true,
        routeName: 'application-builder-preview',
      }).isApplicable()
    ).toBe(true)
  })

  test('is not applicable on the Baserow hostname for other routes', () => {
    expect(
      createType({
        isWebFrontendHostname: true,
        routeName: 'dashboard',
      }).isApplicable()
    ).toBe(false)
    expect(
      createType({
        isWebFrontendHostname: true,
        routeName: undefined,
      }).isApplicable()
    ).toBe(false)
  })
})
