import flushPromises from 'flush-promises'

import IntegrationCreateEditModal from '@baserow/modules/core/components/integrations/IntegrationCreateEditModal'
import MicrosoftIntegrationForm from '@baserow/modules/integrations/microsoft/components/MicrosoftIntegrationForm'
import WorkspaceIntegrationCreateContext from '@baserow/modules/core/components/settings/integrations/WorkspaceIntegrationCreateContext'
import { TestApp } from '@baserow/test/helpers/testApp'

const connected = (extra = {}) => ({
  id: 7,
  type: 'microsoft',
  name: 'Microsoft (alice@contoso.com)',
  connected: true,
  account_email: 'alice@contoso.com',
  account_name: 'Alice',
  account_type: 'work_or_school',
  scopes: ['User.Read'],
  connected_at: '2026-11-20T10:00:00Z',
  connected_by_name: 'Alice',
  ...extra,
})

describe('Microsoft integration', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    testApp.mock.onGet('/integrations/oauth/microsoft/config/').reply(200, {
      configured: true,
      redirect_uri: 'https://b.io/integrations/microsoft/oauth-callback',
      allow_account_switch: true,
      keep_connection_in_published_copies: true,
    })
  })

  afterEach(async () => {
    // Restored here, so a failing assertion can't leak a spy into later tests.
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  const integrationType = () =>
    testApp.getRegistry().get('integration', 'microsoft')

  test('is an OAuth account type that signs in with Microsoft', () => {
    const type = integrationType()

    expect(type.providerName).toBe('Microsoft')
    expect(type.createsItselfWith({ client_mode: 'default' })).toBe(true)
    expect(type.createsItselfWith({ client_mode: 'custom' })).toBe(false)
    expect(type.getDefaultValues()).toEqual({
      name: '',
      client_mode: 'custom',
      client_id: '',
    })
    expect(type.getErrorMessage({ connected: false })).toBe(
      'oauthAccountIntegrationType.errorNotConnected'
    )
  })

  // The type reads the flags from its app, so only Microsoft's is switched off.
  // The registry outlives a test, so the app is put back after each one.
  let originalApp = null
  afterEach(() => {
    if (originalApp) integrationType().app = originalApp
    originalApp = null
  })
  const withoutMicrosoftFlag = () => {
    const type = integrationType()
    originalApp = type.app
    type.app = Object.create(type.app, {
      $featureFlagIsEnabled: {
        value: (flag) => flag !== 'microsoft-integration',
      },
    })
  }

  test('is offered only while its feature flag is on', async () => {
    const offered = async () => {
      const wrapper = await testApp.mount(WorkspaceIntegrationCreateContext)
      return wrapper.vm.integrationTypes.map((type) => type.getType())
    }
    expect(integrationType().isEnabled()).toBe(true)
    expect(await offered()).toContain('microsoft')

    withoutMicrosoftFlag()
    expect(integrationType().isEnabled()).toBe(false)
    expect(await offered()).not.toContain('microsoft')
    expect(await offered()).not.toEqual([])
  })

  async function mountForm(defaultValues) {
    const wrapper = await testApp.mount(MicrosoftIntegrationForm, {
      props: {
        application: { id: 3, integrations: [defaultValues] },
        defaultValues,
        integrationType: integrationType(),
      },
    })
    await flushPromises()
    return wrapper
  }

  test('shows whether the account is a work or a personal one', async () => {
    const work = await mountForm(connected())
    expect(work.text()).toContain('alice@contoso.com')
    expect(work.text()).toContain('microsoftIntegrationForm.workAccount')

    const personal = await mountForm(connected({ account_type: 'personal' }))
    expect(personal.text()).toContain(
      'microsoftIntegrationForm.personalAccount'
    )
  })

  test('adds no separator when the account has no email', async () => {
    const wrapper = await mountForm(connected({ account_email: '' }))

    const detail = wrapper.find('.oauth-account-form__account-detail').text()
    expect(detail).toBe('microsoftIntegrationForm.workAccount')
  })

  test('adds no separator when the email is the account name', async () => {
    const wrapper = await mountForm(
      connected({ account_name: 'alice@contoso.com' })
    )

    const detail = wrapper.find('.oauth-account-form__account-detail').text()
    expect(detail).toBe('microsoftIntegrationForm.workAccount')
  })

  test('separates the email from the account type', async () => {
    const wrapper = await mountForm(connected())

    const detail = wrapper.find('.oauth-account-form__account-detail').text()
    expect(detail).toMatch(
      /^alice@contoso\.com\s*·\s*microsoftIntegrationForm\.workAccount$/
    )
  })

  test('passes the sign-in through to the shared form', async () => {
    const popup = { location: {}, closed: false, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(popup)
    testApp.mock.onPost('/integrations/oauth/microsoft/start/').reply(200, {
      authorization_url:
        'https://login.microsoftonline.com/common/oauth2/v2.0/authorize?state=abc',
    })
    const wrapper = await mountForm({})

    const signIn = wrapper
      .findAll('button')
      .find((b) => b.text().includes('oauthAccountForm.signIn'))
    await signIn.trigger('click')
    await flushPromises()

    expect(JSON.parse(testApp.mock.history.post[0].data)).toMatchObject({
      application_id: 3,
      integration_id: null,
    })
    expect(popup.location.href).toContain('login.microsoftonline.com')
  })

  test("can't sign in while its feature flag is off", async () => {
    withoutMicrosoftFlag()
    const wrapper = await mountForm({})

    expect(integrationType().canSignIn({ configured: true }, {})).toBe(false)
    expect(
      wrapper
        .findAll('button')
        .some((b) => b.text().includes('oauthAccountForm.signIn'))
    ).toBe(false)
  })
  test('only shows custom credentials when no instance app is configured', async () => {
    testApp.mock.onGet('/integrations/oauth/microsoft/config/').reply(200, {
      configured: false,
      redirect_uri: 'https://b.io/integrations/microsoft/oauth-callback',
    })
    const wrapper = await mountForm({})
    expect(wrapper.find('.radio-card').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('microsoftIntegrationForm.saveFirst')
    expect(wrapper.text()).toContain(
      'https://b.io/integrations/microsoft/oauth-callback'
    )
    expect(wrapper.html()).toMatchSnapshot()
  })

  test('offers custom credentials alongside a configured instance app', async () => {
    const wrapper = await mountForm({})
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    const [instanceApp, ownApp] = wrapper.findAll('.radio-card')
    expect(instanceApp.classes()).toContain('radio-card--selected')
    expect(wrapper.find('.oauth-client-form__redirect').exists()).toBe(false)
    await ownApp.trigger('click')
    await flushPromises()
    expect(wrapper.find('.oauth-client-form__redirect-uri').text()).toBe(
      'https://b.io/integrations/microsoft/oauth-callback'
    )
    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('microsoftIntegrationForm.saveFirst')
    expect(wrapper.text()).not.toContain('oauthAccountForm.signIn')
  })

  test('saved custom credentials can sign in without an instance app', async () => {
    testApp.mock.onGet('/integrations/oauth/microsoft/config/').reply(200, {
      configured: false,
      redirect_uri: 'https://b.io/integrations/microsoft/oauth-callback',
    })
    const wrapper = await mountForm(
      connected({
        client_mode: 'custom',
        client_id: 'custom-id',
        has_client_secret: true,
      })
    )
    expect(wrapper.text()).toContain('oauthAccountForm.reconnect')
    expect(
      wrapper.find('input[type="password"]').attributes('placeholder')
    ).toBe('••••••••')
    await wrapper.find('input[type="password"]').setValue('new-secret')
    await flushPromises()
    expect(wrapper.text()).toContain('microsoftIntegrationForm.saveChanges')
    expect(wrapper.text()).not.toContain('oauthAccountForm.reconnectNote')
  })

  test('the create modal switches from OAuth to saving custom credentials', async () => {
    testApp.store.state.auth.user = { id: 1 }
    const application = { id: 3, workspace: { id: 1 }, integrations: [] }
    testApp.mock.onPost('application/3/integrations/').reply((config) => {
      const payload = JSON.parse(config.data)
      expect(payload).toMatchObject({
        type: 'microsoft',
        name: 'Custom Microsoft',
        client_mode: 'custom',
        client_id: 'custom-id',
        client_secret: 'custom-secret',
      })
      return [
        200,
        {
          id: 9,
          ...payload,
          client_secret: undefined,
          has_client_secret: true,
          connected: false,
        },
      ]
    })
    const wrapper = await testApp.mount(IntegrationCreateEditModal, {
      props: {
        application,
        create: true,
        integrationType: integrationType(),
        serviceTypes: ['microsoft_teams_write_message'],
      },
      // The Teleport stub recreates its slot children on parent updates.
      // Use the real teleport so changing mode preserves the form instance.
      global: { stubs: { Teleport: false } },
    })
    wrapper.vm.show()
    await vi.dynamicImportSettled()
    await flushPromises()
    expect(document.body.querySelector('.actions--right button')).toBeNull()
    const ownApp = wrapper
      .findAllComponents({ name: 'RadioCard' })
      .find((card) => card.props('value') === 'custom')
    await ownApp.trigger('click')
    await flushPromises()
    const inputFor = (label) =>
      wrapper
        .findAllComponents({ name: 'FormGroup' })
        .find((group) => group.props('label') === label)
        .find('input')
    await inputFor('integrationEditForm.name').setValue('Custom Microsoft')
    await inputFor('microsoftIntegrationForm.clientId').setValue('custom-id')
    await inputFor('microsoftIntegrationForm.clientSecret').setValue(
      'custom-secret'
    )
    const createButton = document.body.querySelector('.actions--right button')
    expect(createButton.textContent.trim()).toBe('action.create')
    createButton.click()
    await flushPromises()
    expect(wrapper.emitted('created')?.[0]?.[0]?.id).toBe(9)
  })
})
