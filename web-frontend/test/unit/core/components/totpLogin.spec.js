import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test } from 'vitest'

import { TestApp } from '@baserow/test/helpers/testApp'
import TOTPLogin from '@baserow/modules/core/components/auth/TOTPLogin'

describe('TOTPLogin', () => {
  let testApp = null
  let wrapper = null

  beforeEach(async () => {
    testApp = new TestApp()
    wrapper = await testApp.mount(TOTPLogin, {
      props: { email: 'person@example.com', token: 'two-factor-token' },
    })
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const submitCode = async (digits) => {
    const inputs = wrapper.findAll('.auth-code-input__input')
    for (const [index, digit] of [...digits].entries()) {
      await inputs[index].setValue(digit)
    }
    if (digits.length < 6) {
      const verify = wrapper
        .findAll('button')
        .find((b) => b.text() === 'totpLogin.verify')
      await verify.trigger('click')
    }
    await flushPromises()
  }

  const alertTitle = () => wrapper.find('.alert__title').text()
  const sentBody = () => JSON.parse(testApp.mock.history.post[0].data)

  test('shows a network error and sends the typed code', async () => {
    testApp.mock.onPost('/two-factor-auth/verify/').networkError()
    await submitCode('123456')
    expect(sentBody().code).toBe('123456')
    expect(alertTitle()).toBe('clientHandler.networkErrorTitle')
  })

  test('shows verification failed for an empty code', async () => {
    testApp.mock
      .onPost('/two-factor-auth/verify/')
      .reply(400, { error: 'ERROR_REQUEST_BODY_VALIDATION', detail: {} })
    await submitCode('')
    expect(alertTitle()).toBe('totpLogin.verificationFailed')
  })

  test('shows login expired when the sign-in token is no longer valid', async () => {
    testApp.mock
      .onPost('/two-factor-auth/verify/')
      .reply(401, { error: 'ERROR_TWO_FACTOR_AUTH_INVALID_TOKEN' })
    await submitCode('123456')
    expect(wrapper.emitted('expired')[0][0].title).toBe(
      'totpLogin.loginExpired'
    )
  })

  test('shows a network error for a backup code', async () => {
    testApp.mock.onPost('/two-factor-auth/verify/').networkError()
    await wrapper.find('.auth__action-link a').trigger('click')
    await wrapper.find('input[placeholder="XXXXX-XXXXX"]').setValue('AB-12')
    await wrapper
      .findAll('button')
      .find((b) => b.text() === 'totpLogin.authenticate')
      .trigger('click')
    await flushPromises()
    expect(sentBody().backup_code).toBe('AB-12')
    expect(alertTitle()).toBe('clientHandler.networkErrorTitle')
  })
})
