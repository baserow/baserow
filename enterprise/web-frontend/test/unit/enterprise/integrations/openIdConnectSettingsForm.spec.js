import { afterEach, beforeEach, describe, expect, test } from 'vitest'
import { TestApp } from '@baserow/test/helpers/testApp'
import OpenIdConnectSettingsForm from '@baserow_enterprise/components/admin/forms/OpenIdConnectSettingsForm.vue'

describe('OpenIdConnectSettingsForm secret', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  const mountForm = async (values) => {
    const defaultValues = {
      id: 1,
      type: 'openid_connect',
      name: 'Provider',
      base_url: 'https://idp.example.com',
      client_id: 'client',
      ...values,
    }
    const wrapper = await testApp.mount(OpenIdConnectSettingsForm, {
      props: {
        authProviders: {},
        authProvider: defaultValues,
        authProviderType: testApp
          .getApp()
          .$registry.get('appAuthProvider', 'openid_connect'),
        defaultValues,
      },
      slots: { config: '<div />' },
    })
    const fill = async (field, value) => {
      await wrapper.findComponent({ ref: field }).find('input').setValue(value)
      const provider = wrapper.emitted('values-changed').at(-1)[0]
      // The host of the form gives the edits back as default values.
      await wrapper.setProps({
        defaultValues: { ...defaultValues, ...provider },
      })
      return JSON.parse(JSON.stringify(provider))
    }
    // The rules are lazy, so they only run once the form is touched.
    wrapper.vm.touch()
    return { wrapper, fill }
  }

  test('a stored secret can stay blank and is left out of the values', async () => {
    const { wrapper, fill } = await mountForm({ has_secret: true })

    expect(wrapper.vm.isFormValid()).toBe(true)
    expect(await fill('name', 'Renamed')).not.toHaveProperty('secret')
    expect(await fill('secret', 'new')).toHaveProperty('secret', 'new')
    expect(await fill('secret', '')).not.toHaveProperty('secret')
    expect(wrapper.vm.isFormValid()).toBe(true)
  })

  test.each(['base_url', 'client_id'])(
    'a stored secret must be entered again when the %s changes',
    async (field) => {
      const { wrapper, fill } = await mountForm({ has_secret: true })

      await fill(field, 'https://other.example.com')
      expect(wrapper.vm.isFormValid()).toBe(false)
      expect(wrapper.text()).toContain('oauthSettingsForm.secretAgain')

      await fill('secret', 'new')
      expect(wrapper.vm.isFormValid()).toBe(true)
    }
  )

  test('a provider without a stored secret needs one', async () => {
    const { wrapper, fill } = await mountForm({ has_secret: false })

    expect(wrapper.vm.isFormValid()).toBe(false)
    await fill('secret', 'new')
    expect(wrapper.vm.isFormValid()).toBe(true)
  })
})
