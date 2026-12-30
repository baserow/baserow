import WebhookCall from '@baserow/modules/database/components/webhook/WebhookCall'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('WebhookCall', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each(["A webhook header can't be decrypted.", ''])(
    'shows why a call failed: "%s"',
    async (error) => {
      const wrapper = await testApp.mount(WebhookCall, {
        props: {
          call: {
            event_type: 'rows.created',
            called_time: '2026-12-29T10:00:00Z',
            called_url: 'https://example.com',
            request: null,
            response: null,
            response_status: null,
            error,
          },
        },
      })

      const alert = wrapper.find('.webhook__call-error')
      expect(alert.exists()).toBe(error !== '')
      if (error) {
        expect(alert.text()).toBe(error)
      }
    }
  )
})
