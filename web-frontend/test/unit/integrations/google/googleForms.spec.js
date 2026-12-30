import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import GoogleForm from '@baserow/modules/integrations/google/components/GoogleForm'
import GoogleGmailSendEmailServiceForm from '@baserow/modules/integrations/google/components/GoogleGmailSendEmailServiceForm'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'

describe('Google integration and Gmail forms', () => {
  let testApp
  let application
  beforeEach(async () => {
    testApp = new TestApp()
    testApp.mock.onGet('/integrations/oauth/google/config/').reply(200, {
      configured: true,
      redirect_uri: 'https://example.com/integrations/google/oauth-callback',
    })
    await testApp.store.dispatch('application/forceCreate', {
      id: 100,
      name: 'Database',
      type: 'database',
      workspace: { id: 1 },
      tables: [],
    })
    application = testApp.store.getters['application/get'](100)
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  test('custom client is offered before saving without submitting an untouched secret', async () => {
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: false })
    const wrapper = await testApp.mount(GoogleForm, {
      props: { application, defaultValues: {} },
    })
    await flushPromises()
    expect(wrapper.vm.getFormValues()).toEqual({
      client_mode: 'custom',
      client_id: '',
    })
    expect(
      wrapper.find('input[type="password"]').attributes('placeholder')
    ).toBe('googleIntegration.clientSecretPlaceholder')
    expect(wrapper.text()).not.toContain('googleIntegration.signInThrough')
    expect(wrapper.text()).toContain('googleIntegration.clientId')
    expect(wrapper.text()).toContain('googleIntegration.saveFirst')
    expect(wrapper.text()).not.toContain('googleIntegration.saveChanges')
    expect(wrapper.text()).not.toContain('googleIntegration.clientSecretKeep')
    expect(wrapper.html()).toMatchSnapshot()
  })

  test('saved custom client offers to keep its secret and warns only after a client change', async () => {
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: false })
    const integration = {
      id: 9,
      name: 'Google',
      type: 'google',
      connected: false,
      client_mode: 'custom',
      client_id: 'custom-client',
      has_client_secret: true,
    }
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration,
    })
    const wrapper = await testApp.mount(GoogleForm, {
      props: { application, defaultValues: integration },
    })
    await flushPromises()
    const secretInput = wrapper.find('input[type="password"]')
    expect(secretInput.attributes('placeholder')).toBe('••••••••')
    expect(secretInput.element.value).toBe('')
    expect(wrapper.vm.getFormValues()).not.toHaveProperty('client_secret')
    expect(wrapper.text()).toContain('googleIntegration.clientSecretKeep')
    expect(wrapper.text()).not.toContain('googleIntegration.saveChanges')
    expect(wrapper.text()).not.toContain('googleIntegration.saveFirst')

    await wrapper.find('input[type="password"]').setValue('new-secret')
    expect(wrapper.text()).toContain('googleIntegration.saveChanges')
    expect(wrapper.text()).not.toContain('googleIntegration.saveFirst')
  })

  test.each([
    { defaults: {}, expected: 'default' },
    { defaults: { id: 9, client_mode: 'custom' }, expected: 'custom' },
    {
      defaults: { client_mode: 'custom', client_id: 'custom-client' },
      expected: 'custom',
    },
  ])(
    'configured global client respects existing choices: %j',
    async ({ defaults, expected }) => {
      const wrapper = await testApp.mount(GoogleForm, {
        props: { application, defaultValues: defaults },
      })
      await flushPromises()
      expect(wrapper.vm.getFormValues().client_mode).toBe(expected)
    }
  )

  test('Gmail composer follows SMTP labels, placeholders and field order', async () => {
    const wrapper = await testApp.mount(GoogleGmailSendEmailServiceForm, {
      props: { application },
      global: {
        provide: {
          formulaComponent: { template: '<input />' },
          dataProvidersAllowed: [],
        },
      },
    })
    expect(wrapper.html()).toMatchSnapshot()
  })

  test('Gmail integration dropdown asks for Gmail access when creating an account', async () => {
    const wrapper = await testApp.mount(GoogleGmailSendEmailServiceForm, {
      props: { application },
      global: {
        provide: {
          formulaComponent: { template: '<input />' },
          dataProvidersAllowed: [],
        },
      },
    })
    expect(
      wrapper.findComponent(IntegrationDropdown).props('serviceTypes')
    ).toEqual(['google_gmail_send_email'])
  })

  test.each([
    { scopes: [], required: ['gmail.send'], consent: true },
    { scopes: ['gmail.send'], required: ['gmail.send'], consent: false },
    { scopes: ['GMAIL.SEND'], required: ['gmail.send'], consent: false },
    {
      scopes: ['gmail.send'],
      required: ['gmail.send', 'extra.scope'],
      consent: true,
    },
    { scopes: [], required: [], consent: false },
  ])(
    'Gmail consent follows backend scopes: %j',
    async ({ scopes, required, consent }) => {
      await testApp.store.dispatch('integration/forceCreate', {
        application,
        integration: {
          id: 9,
          name: 'Google',
          type: 'google',
          connected: true,
          account_email: 'sender@example.com',
          scopes,
        },
      })
      const wrapper = await testApp.mount(GoogleGmailSendEmailServiceForm, {
        props: {
          application,
          defaultValues: { integration_id: 9 },
          service: { required_scopes: required },
        },
        global: {
          provide: {
            formulaComponent: { template: '<input />' },
            dataProvidersAllowed: [],
          },
        },
      })
      // A connected account that lacks the permission is asked for it in
      // the account card.
      expect(wrapper.text().includes('googleGmail.allowAccess')).toBe(consent)
      expect(wrapper.vm.getFormValues().integration_id).toBe(9)
    }
  )

  test('saved installation client can switch to custom after global configuration is removed', async () => {
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: false })
    const integration = {
      id: 9,
      name: 'Google',
      type: 'google',
      connected: false,
      client_mode: 'default',
      client_id: '',
      has_client_secret: false,
    }
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration,
    })
    const wrapper = await testApp.mount(GoogleForm, {
      props: { application, defaultValues: integration },
    })
    await flushPromises()
    const [baserowApp, ownApp] = wrapper.findAll('.radio-card')
    expect(baserowApp.classes()).toContain('radio-card--selected')
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    expect(wrapper.html()).toMatchSnapshot()

    await ownApp.trigger('click')
    expect(wrapper.vm.getFormValues().client_mode).toBe('custom')

    expect(wrapper.text()).toContain('googleIntegration.clientId')
    expect(wrapper.find('input[type="password"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('googleIntegration.signInThrough')
    expect(wrapper.text()).toContain('googleIntegration.saveChanges')
  })

  test('the installation client needs no client settings', async () => {
    const integration = {
      id: 9,
      name: 'Google',
      type: 'google',
      connected: false,
      client_mode: 'default',
      client_id: '',
      has_client_secret: true,
    }
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration,
    })
    const wrapper = await testApp.mount(GoogleForm, {
      props: { application, defaultValues: integration },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('googleIntegration.signInThrough')
    expect(wrapper.text()).toContain('googleIntegration.account')
    // The redirect URI only matters for a custom client.
    expect(wrapper.find('.oauth-client-form__redirect').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)

    await wrapper.findAll('.radio-card')[1].trigger('click')
    expect(wrapper.find('.oauth-client-form__redirect-uri').text()).toBe(
      'https://example.com/integrations/google/oauth-callback'
    )
    expect(wrapper.text()).toContain('googleIntegration.saveChanges')
    expect(wrapper.vm.getFormValues()).not.toHaveProperty('client_secret')
  })

  test('creating an integration with an own app shows the setup steps', async () => {
    testApp.mock.onGet('/integrations/oauth/google/config/').reply(200, {
      configured: false,
      redirect_uri: 'https://example.com/integrations/google/oauth-callback',
    })
    const wrapper = await testApp.mount(GoogleForm, {
      props: { application, defaultValues: {} },
    })
    await flushPromises()
    const steps = wrapper.findAll('.google-setup-steps__step')
    expect(steps).toHaveLength(4)
    const links = wrapper.findAll('.google-setup-steps a')
    expect(links.map((link) => link.attributes('href'))).toEqual([
      'https://console.cloud.google.com/apis/library/gmail.googleapis.com',
      'https://console.cloud.google.com/auth/audience',
      'https://console.cloud.google.com/auth/clients',
    ])
    links.forEach((link) => {
      expect(link.attributes('target')).toBe('_blank')
      expect(link.attributes('rel')).toBe('noopener noreferrer')
    })
    expect(steps[2].find('.oauth-client-form__redirect-uri').text()).toBe(
      'https://example.com/integrations/google/oauth-callback'
    )
    expect(steps[3].find('input[type="password"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('googleIntegration.redirectUriHelp')
    expect(wrapper.text()).not.toContain('googleIntegration.showSetupSteps')
  })

  test('editing an own app keeps the form compact until the steps are asked for', async () => {
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: false })
    const integration = {
      id: 9,
      name: 'Google',
      type: 'google',
      connected: false,
      client_mode: 'custom',
      client_id: 'custom-client',
      has_client_secret: true,
    }
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration,
    })
    const wrapper = await testApp.mount(GoogleForm, {
      props: { application, defaultValues: integration },
    })
    await flushPromises()
    expect(wrapper.find('.google-setup-steps').exists()).toBe(false)
    expect(wrapper.find('.oauth-client-form__client-fields').exists()).toBe(
      true
    )
    expect(wrapper.text()).toContain('googleIntegration.redirectUriHelp')
    const toggle = wrapper
      .findAll('button')
      .find((b) => b.text() === 'googleIntegration.showSetupSteps')
    expect(toggle).toBeDefined()

    await wrapper.find('input[type="text"]').setValue('new-client')
    await toggle.trigger('click')

    expect(wrapper.findAll('.google-setup-steps__step')).toHaveLength(4)
    expect(toggle.text()).toBe('googleIntegration.hideSetupSteps')
    expect(wrapper.text()).not.toContain('googleIntegration.redirectUriHelp')
    const credentialsStep = wrapper.findAll('.google-setup-steps__step')[3]
    expect(credentialsStep.find('input[type="text"]').element.value).toBe(
      'new-client'
    )
    // The stored secret is kept in the steps as in the compact form.
    expect(credentialsStep.text()).toContain(
      'googleIntegration.clientSecretKeep'
    )
    expect(
      credentialsStep.find('input[type="password"]').attributes('placeholder')
    ).toBe('••••••••')
    expect(wrapper.vm.getFormValues().client_id).toBe('new-client')
  })

  test.each([{ saved: false }, { saved: true }])(
    'the installation client shows no setup steps, and switching to an own app shows them: %j',
    async ({ saved }) => {
      const integration = {
        id: 9,
        name: 'Google',
        type: 'google',
        connected: false,
        client_mode: 'default',
        client_id: '',
        has_client_secret: false,
      }
      if (saved) {
        await testApp.store.dispatch('integration/forceCreate', {
          application,
          integration,
        })
      }
      const wrapper = await testApp.mount(GoogleForm, {
        props: { application, defaultValues: saved ? integration : {} },
      })
      await flushPromises()
      expect(wrapper.vm.getFormValues().client_mode).toBe('default')
      expect(wrapper.find('.google-setup-steps').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('googleIntegration.showSetupSteps')
      expect(wrapper.text()).not.toContain('googleIntegration.hideSetupSteps')

      // Only an own app needs the setup in Google Cloud Console. A saved
      // integration switching to one sets it up for the first time too.
      await wrapper.findAll('.radio-card')[1].trigger('click')
      expect(wrapper.find('.google-setup-steps').exists()).toBe(true)
      expect(wrapper.text()).not.toContain('googleIntegration.showSetupSteps')
      expect(wrapper.text()).not.toContain('googleIntegration.hideSetupSteps')
    }
  )
})

describe('Google form in the integration editor', () => {
  test('the editor saves composition form values through its existing parent form', async () => {
    const { default: IntegrationEditForm } =
      await import('@baserow/modules/core/components/integrations/IntegrationEditForm')
    const testApp = new TestApp()
    try {
      await testApp.store.dispatch('application/forceCreate', {
        id: 101,
        type: 'database',
        name: 'Database',
        workspace: { id: 1 },
        tables: [],
      })
      const application = testApp.store.getters['application/get'](101)
      const wrapper = await testApp.mount(IntegrationEditForm, {
        props: {
          application,
          integrationType: testApp._app.$registry.get('integration', 'google'),
          defaultValues: {
            name: 'My account',
            client_mode: 'custom',
            client_id: 'google-client',
          },
        },
      })
      expect(wrapper.vm.getFormValues()).toEqual({
        name: 'My account',
        client_mode: 'custom',
        client_id: 'google-client',
      })
      await wrapper.find('input[type="password"]').setValue('new-secret')
      expect(wrapper.vm.getFormValues().client_secret).toBe('new-secret')
    } finally {
      await testApp.afterEach()
    }
  })
})

const GMAIL_SCOPE = 'https://www.googleapis.com/auth/gmail.send'

describe('Gmail public action validation', () => {
  test('accepts redacted public services but rejects empty editor recipients', async () => {
    const testApp = new TestApp()
    try {
      const kind = testApp._app.$registry.get(
        'service',
        'google_gmail_send_email'
      )
      expect(
        kind.getErrorMessage({ service: { integration_id: 9 } })
      ).toBeNull()
      expect(
        kind.getErrorMessage({ service: { integration_id: 9, to_emails: {} } })
      ).toBe('googleGmail.recipientRequired')
    } finally {
      await testApp.afterEach()
    }
  })

  test('reports a disconnected Google account of the application', async () => {
    const testApp = new TestApp()
    try {
      await testApp.store.dispatch('application/forceCreate', {
        id: 102,
        type: 'database',
        name: 'Database',
        workspace: { id: 1 },
        tables: [],
      })
      const application = testApp.store.getters['application/get'](102)
      await testApp.store.dispatch('integration/forceCreate', {
        application,
        integration: {
          id: 9,
          name: 'Google',
          type: 'google',
          connected: false,
        },
      })
      const kind = testApp._app.$registry.get(
        'service',
        'google_gmail_send_email'
      )
      expect(
        kind.getErrorMessage({
          service: { integration_id: 9, to_emails: { formula: "'a@b.c'" } },
          application,
        })
      ).toBe('oauthAccountIntegrationType.errorNotConnected')
    } finally {
      await testApp.afterEach()
    }
  })

  test.each([
    {
      scopes: [],
      service: { required_scopes: [GMAIL_SCOPE] },
      expected: 'googleGmail.permissionRequired',
    },
    {
      scopes: [GMAIL_SCOPE],
      service: { required_scopes: [GMAIL_SCOPE] },
      expected: null,
    },
    // Published services don't carry the scopes they need.
    { scopes: [], service: {}, expected: null },
  ])(
    'reports a connected account missing the Gmail permission: %j',
    async ({ scopes, service, expected }) => {
      const testApp = new TestApp()
      try {
        await testApp.store.dispatch('application/forceCreate', {
          id: 103,
          type: 'database',
          name: 'Database',
          workspace: { id: 1 },
          tables: [],
        })
        const application = testApp.store.getters['application/get'](103)
        await testApp.store.dispatch('integration/forceCreate', {
          application,
          integration: {
            id: 9,
            name: 'Google',
            type: 'google',
            connected: true,
            account_email: 'sender@example.com',
            scopes,
          },
        })
        const kind = testApp._app.$registry.get(
          'service',
          'google_gmail_send_email'
        )
        expect(
          kind.getErrorMessage({
            service: {
              integration_id: 9,
              to_emails: { formula: "'a@b.c'" },
              ...service,
            },
            application,
          })
        ).toBe(expected)
      } finally {
        await testApp.afterEach()
      }
    }
  )
})
