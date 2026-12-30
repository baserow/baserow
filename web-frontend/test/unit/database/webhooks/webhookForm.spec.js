import WebhookForm from '@baserow/modules/database/components/webhook/WebhookForm'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('Webhook form Input Tests', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(() => {
    testApp.afterEach()
  })

  function mountWebhookForm(defaultValues = {}) {
    return testApp.mount(WebhookForm, {
      propsData: {
        table: { id: 1 },
        database: { id: 2, workspace: { id: 3 } },
        fields: [{ id: 1, name: 'Name', type: 'text' }],
        views: [],
        defaultValues,
      },
    })
  }

  test('only the incomplete header input references the validation message', async () => {
    const wrapper = await mountWebhookForm()
    await wrapper.get('.webhook__header-key input').setValue('Accept')
    const [key, value, nextKey, nextValue] = wrapper.findAll(
      '.webhook__header input'
    )
    await value.trigger('blur')
    for (const field of [key, nextKey, nextValue]) {
      expect(field.attributes('aria-invalid')).toBeUndefined()
      expect(field.attributes('aria-describedby')).toBeUndefined()
    }
    expect(value.attributes('aria-invalid')).toBe('true')
    expect(wrapper.get('#' + value.attributes('aria-describedby')).text()).toBe(
      'webhookForm.errors.invalidHeaders'
    )
    await value.setValue('text/plain')
    expect(value.attributes('aria-invalid')).toBeUndefined()
    expect(value.attributes('aria-describedby')).toBeUndefined()
  })

  test('an unreadable header is explained and kept until a value is entered', async () => {
    const wrapper = await mountWebhookForm({
      name: 'Webhook',
      url: 'https://example.com',
      headers: { Authorization: null, Accept: 'text/plain' },
    })
    const [name, value] = wrapper.findAll('.webhook__header input')
    const warning = () => wrapper.find('.control__messages--warning')

    expect(warning().text()).toBe('webhookForm.unreadableHeaders')
    expect(wrapper.vm.unreadableHeaderNames).toEqual(['Authorization'])
    expect(name.element.disabled).toBe(true)

    await wrapper.get('form').trigger('submit')
    const [[kept]] = wrapper.emitted('submitted')
    expect(kept.headers).toEqual({ Authorization: null, Accept: 'text/plain' })

    await value.setValue('Bearer 2')
    expect(warning().exists()).toBe(false)
    expect(name.element.disabled).toBe(false)

    await wrapper.get('form').trigger('submit')
    const [, [entered]] = wrapper.emitted('submitted')
    expect(entered.headers.Authorization).toBe('Bearer 2')

    await value.setValue('')
    expect(warning().text()).toBe('webhookForm.unreadableHeaders')
    expect(name.element.disabled).toBe(true)

    await wrapper.get('form').trigger('submit')
    const [, , [cleared]] = wrapper.emitted('submitted')
    expect(cleared.headers.Authorization).toBe(null)
  })

  test.each(['', '   '])('the header value "%s" is refused', async (blank) => {
    const wrapper = await mountWebhookForm({
      name: 'Webhook',
      url: 'https://example.com',
      headers: { Accept: 'text/plain' },
    })

    await wrapper.get('.webhook__header-value input').setValue(blank)
    await wrapper.get('form').trigger('submit')

    expect(wrapper.emitted('submitted')).toBeUndefined()
  })

  async function changeURL(wrapper, urlValue) {
    const urlInput = wrapper.find(
      'input[placeholder="webhookForm.inputLabels.url"]'
    )

    urlInput.element.value = urlValue
    await urlInput.trigger('input')
    await urlInput.trigger('blur')
  }

  test('WebhookForm displays an error on missing URL', async () => {
    const wrapper = await mountWebhookForm()
    await changeURL(wrapper, '')

    wrapper.vm.v$.values.url.$touch()

    expect(wrapper.vm.v$.values.url.required.$invalid).toBe(true)
  })

  test('WebhookForm displays an error on too long URL', async () => {
    const wrapper = await mountWebhookForm()
    await changeURL(wrapper, 'http://google.de/' + 'a'.repeat(2001 - 16))
    wrapper.vm.v$.values.url.$touch()
    expect(wrapper.vm.v$.values.url.maxLength.$invalid).toBe(true)
  })

  test('WebhookForm displays an error on invalid URL', async () => {
    const wrapper = await mountWebhookForm()
    await changeURL(wrapper, 'htt://google.de')

    wrapper.vm.v$.values.url.$touch()
    expect(wrapper.vm.v$.values.url.isValidURLWithHttpScheme.$invalid).toBe(
      true
    )
  })
})
