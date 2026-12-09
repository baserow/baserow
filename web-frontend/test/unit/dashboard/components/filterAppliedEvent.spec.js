import { TestApp } from '@baserow/test/helpers/testApp'
import { providePosthog } from '@baserow/test/helpers/posthog'
import TextFilterWidget from '@baserow/modules/dashboard/components/widget/TextFilterWidget'

const widget = {
  id: 1,
  type: 'text_filter',
  title: 'Search',
  placeholder: 'Type here',
  default_value: '',
}

let testApp, posthog

beforeEach(() => {
  testApp = new TestApp()
  posthog = providePosthog(testApp.nuxtApp)
})
afterEach(() => {
  testApp.store.commit('dashboardApplication/RESET')
  testApp.afterEach()
})

const typeInFilter = async (storePrefix = '') => {
  await testApp.store.dispatch(
    `${storePrefix}dashboardApplication/forceSetWidgets`,
    [widget]
  )
  const wrapper = await testApp.mount(TextFilterWidget, {
    props: { widget, storePrefix },
  })
  const input = wrapper.get('input')
  await input.setValue('F')
  await input.setValue('Fr')
  await input.setValue('France')
  return wrapper
}

describe('dashboard_filter_applied', () => {
  test('is sent once the viewer stops typing, with the widget type only', async () => {
    const wrapper = await typeInFilter()

    // Debounced: nothing is sent while the viewer is still typing.
    expect(posthog.capture).not.toHaveBeenCalled()

    // Leaving the dashboard sends what was still waiting.
    wrapper.unmount()
    expect(posthog.capture.mock.calls).toEqual([
      ['dashboard_filter_applied', { widget_type: 'text_filter' }],
    ])
  })

  test('is never sent from a public dashboard', async () => {
    testApp.store.commit('dashboardApplication/SET_PUBLIC', {
      slug: 'shared',
      authToken: null,
    })
    const wrapper = await typeInFilter()
    wrapper.unmount()
    expect(posthog.capture).not.toHaveBeenCalled()
  })

  test('is never sent from the preview of a template', async () => {
    const wrapper = await typeInFilter('template/')
    wrapper.unmount()
    expect(posthog.capture).not.toHaveBeenCalled()
  })
})
