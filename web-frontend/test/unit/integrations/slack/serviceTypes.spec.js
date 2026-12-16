import { TestApp } from '@baserow/test/helpers/testApp'

describe('SlackWriteMessageServiceType.getErrorMessage', () => {
  let testApp = null

  beforeAll(() => {
    testApp = new TestApp()
  })

  afterEach(() => {
    testApp.afterEach()
  })

  const serviceType = () =>
    testApp._app.$registry.get('service', 'slack_write_message')

  test('a half-filled service is described rather than thrown over', () => {
    // The form starts with `text: {}` and an empty channel, and the button
    // editor asks for this message on every render, so each step of filling
    // the form in has to be readable.
    const partial = [
      {},
      { integration_id: null, channel: '', text: {} },
      { integration_id: 1, channel: '' },
      { integration_id: 1, channel: '', text: {} },
      { integration_id: 1, channel: null, text: { formula: "'hi'" } },
      { integration_id: 1, channel: 'general', text: {} },
      { integration_id: 1, channel: 'general', text: { formula: '' } },
    ]
    for (const service of partial) {
      expect(() => serviceType().getErrorMessage({ service })).not.toThrow()
      expect(serviceType().getErrorMessage({ service })).toBeTruthy()
    }
  })

  test('a filled service has nothing to say', () => {
    const service = {
      integration_id: 1,
      channel: 'general',
      text: { formula: "'hi'" },
    }

    expect(serviceType().getErrorMessage({ service })).toBeFalsy()
  })

  test('each missing part of a service has its own message', () => {
    const t = (key) => testApp._app.$i18n.t(key)
    const filled = {
      integration_id: 1,
      channel: 'general',
      text: { formula: "'hi'" },
    }

    expect(
      serviceType().getErrorMessage({
        service: { ...filled, integration_id: null },
      })
    ).toBe(t('serviceType.slackWriteMessageMissingIntegration'))
    expect(
      serviceType().getErrorMessage({ service: { ...filled, channel: '' } })
    ).toBe(t('serviceType.slackWriteMessageMissingChannel'))
    expect(
      serviceType().getErrorMessage({ service: { ...filled, text: {} } })
    ).toBe(t('serviceType.slackWriteMessageMissingMessage'))
  })

  test('a service without its channel and message is only checked for its bot', () => {
    // What a published or previewed page receives: the channel and the
    // message are not part of it.
    const service = { id: 1, type: 'slack_write_message', integration_id: 1 }

    expect(serviceType().getErrorMessage({ service })).toBeFalsy()
    expect(
      serviceType().getErrorMessage({
        service: { ...service, integration_id: null },
      })
    ).toBeTruthy()
  })
})
