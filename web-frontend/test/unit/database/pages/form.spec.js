import { vi } from 'vitest'

import { TestApp } from '@baserow/test/helpers/testApp'
import FormPage from '@baserow/modules/database/pages/form'

const SLUG = 'form-slug'

describe('Public form page', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    testApp.mock.onGet('/settings/').reply(200, {})
    testApp.mock.onGet(`/database/views/form/${SLUG}/submit/`).reply(200, {
      title: 'Form',
      description: '',
      cover_image: null,
      logo_image: null,
      submit_text: 'Submit',
      mode: 'form',
      show_logo: true,
      fields: [
        {
          name: 'Name',
          description: '',
          required: false,
          order: 1,
          field: { id: 1, name: 'Name', type: 'text', text_default: '' },
          show_when_matching_conditions: false,
          condition_type: 'AND',
          conditions: [],
          condition_groups: [],
          field_component: 'default',
          include_all_select_options: true,
          allowed_select_options: [],
        },
      ],
    })
  })

  afterEach(async () => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    await testApp.afterEach()
  })

  async function submitForm(redirectUrl) {
    testApp.mock.onPost(`/database/views/form/${SLUG}/submit/`).reply(200, {
      row_id: 42,
      submit_action: 'REDIRECT',
      submit_action_message: '',
      submit_action_redirect_url: redirectUrl,
    })
    const assign = vi.fn()
    vi.stubGlobal('location', { href: window.location.href, assign })
    const page = await testApp.mount(FormPage, { route: `/form/${SLUG}` })

    vi.useFakeTimers()
    await page.find('form').trigger('submit')
    await vi.advanceTimersByTimeAsync(4000)
    return { page, assign }
  }

  test('redirects to the configured URL after submitting', async () => {
    const { assign } = await submitForm('https://example.com/?row={row_id}')

    expect(assign).toHaveBeenCalledWith('https://example.com/?row=42')
  })

  test.each(['custom:value', 'custom://example.com/'])(
    'thanks the visitor instead of redirecting to %j',
    async (redirectUrl) => {
      const { page, assign } = await submitForm(redirectUrl)

      expect(page.text()).toContain('Thanks for submitting the form!')
      expect(page.text()).not.toContain('being redirected')
      expect(assign).not.toHaveBeenCalled()
    }
  )
})
