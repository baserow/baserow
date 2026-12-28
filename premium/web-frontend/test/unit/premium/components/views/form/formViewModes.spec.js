import { flushPromises } from '@vue/test-utils'

import { PremiumTestApp } from '@baserow_premium_test/helpers/premiumTestApp'
import FormViewModeSurvey from '@baserow_premium/components/views/form/FormViewModeSurvey'
import FormViewModeForm from '@baserow/modules/database/components/view/form/FormViewModeForm'

describe('Public form modes', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new PremiumTestApp()
  })

  afterEach(() => testApp.afterEach())

  test.each([FormViewModeForm, FormViewModeSurvey])(
    '%#: sends an email address with non-English letters and skips images',
    async (mode) => {
      const wrapper = await testApp.mount(mode, {
        props: {
          modelValue: { field_1: 'Dörte@example.com' },
          loading: false,
          submitted: false,
          title: 'Sign up',
          description: '',
          coverImage: null,
          logoImage: { url: 'http://localhost/logo.png' },
          submitText: 'Send',
          isRedirect: false,
          submitActionRedirectUrl: '',
          submitActionMessage: '',
          allFields: [],
          visibleFields: [
            {
              name: 'Email',
              field: { id: 1, name: 'Email', type: 'email' },
              field_component: 'default',
              _: { touched: false, hiddenViaQueryParam: false },
            },
          ],
          showLogo: false,
        },
        global: { stubs: { FormViewFooterLinks: true } },
      })

      wrapper.find('form').element.requestSubmit()
      await flushPromises()

      expect(wrapper.emitted('submit')).toHaveLength(1)
      expect(
        wrapper.findAll('img').every((img) => img.attributes('alt') === '')
      ).toBe(true)
    }
  )
})
