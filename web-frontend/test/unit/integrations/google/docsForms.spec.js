import { TestApp } from '@baserow/test/helpers/testApp'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'

describe('Google Docs', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([
    'create_document',
    'append_text',
    'replace_text',
    'create_from_template',
    'read_document',
  ])('configures %s with its own consent', async (operation) => {
    const type = 'google_docs_' + operation
    const registry = testApp.getRegistry()
    const serviceType = registry.get('service', type)
    expect(registry.get('node', type).serviceType).toBe(serviceType)
    const read = operation === 'read_document'
    if (!read) {
      expect(registry.get('databaseWorkflowActionType', type).serviceType).toBe(
        serviceType
      )
      expect(registry.get('workflowAction', type).serviceType).toBe(serviceType)
    }
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: true })
    await testApp.store.dispatch('application/forceCreate', {
      id: 100,
      name: 'Test',
      type: 'database',
      workspace: { id: 1 },
      tables: [],
    })
    const application = testApp.store.getters['application/get'](100)
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration: {
        type: 'google',
        id: 10,
        name: 'Google',
        connected: true,
        scopes: [],
      },
    })
    const service = { type, integration_id: 10, required_scopes: ['scope'] }
    const wrapper = await testApp.mount(serviceType.formComponent, {
      props: { serviceType, application, service, defaultValues: service },
      global: {
        provide: {
          formulaComponent: { template: '<input />' },
          dataProvidersAllowed: [],
          ...(read ? { dataSourceIntegrationId: 10 } : {}),
        },
      },
    })
    expect(wrapper.findComponent(IntegrationDropdown).exists()).toBe(!read)
    expect(
      wrapper.findComponent(OAuthAccountForm).props('serviceTypes')
    ).toEqual([type])
    expect(wrapper.text()).toContain('googleDocs.consentRequired')
    expect(
      wrapper
        .findAll('input[placeholder]')
        .map((input) => input.attributes('placeholder'))
    ).toMatchSnapshot()
  })
})

describe('Google Docs trigger filters', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each(['created', 'updated'])(
    'shows document filters for %s events',
    async (event) => {
      const type = 'google_docs_document_' + event
      const node = testApp.getRegistry().get('node', type)
      expect(node.isTrigger).toBe(true)
      expect(node.name).toBe('googleDocs.' + type)
      const wrapper = await testApp.mount(node.formComponent, {
        props: {
          serviceType: node.serviceType,
          service: { type },
          defaultValues: {},
        },
      })
      expect(wrapper.text()).toContain('googleDrive.folder_id')
      expect(wrapper.text()).toContain('googleDrive.file_id')
      expect(wrapper.text()).not.toContain('googleDrive.mime_type')
      expect(node.serviceType.fixedMimeType).toBe(
        'application/vnd.google-apps.document'
      )
    }
  )
})
