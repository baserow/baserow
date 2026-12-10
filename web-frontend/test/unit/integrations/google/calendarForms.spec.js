import { flushPromises } from '@vue/test-utils'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'
import { TestApp } from '@baserow/test/helpers/testApp'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import DatabaseWorkflowActionWithService from '@baserow/modules/database/components/field/DatabaseWorkflowActionWithService'
import GoogleCalendarServiceForm from '@baserow/modules/integrations/google/components/GoogleCalendarServiceForm'

const operations = [
  'create_event',
  'get_event',
  'update_event',
  'delete_event',
  'list_events',
  'list_calendars',
]
describe('Google Calendar actions', () => {
  let testApp
  let application
  beforeEach(async () => {
    testApp = new TestApp()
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

  test.each(operations)(
    '%s exposes its fields and product actions',
    async (operation) => {
      const type = `google_calendar_${operation}`
      const kind = testApp.getRegistry().get('service', type)
      const wrapper = await testApp.mount(GoogleCalendarServiceForm, {
        props: {
          application,
          serviceType: kind,
          service: { type, required_scopes: [] },
        },
        global: {
          provide: {
            formulaComponent: { template: '<input />' },
            dataProvidersAllowed: [],
          },
        },
      })
      await flushPromises()
      expect(wrapper.html()).toMatchSnapshot()
      for (const registry of [
        'node',
        'workflowAction',
        'databaseWorkflowActionType',
      ]) {
        expect(testApp.getRegistry().get(registry, type).serviceType).toBe(kind)
      }
      const values = wrapper.vm.getFormValues()
      if (operation === 'list_calendars') {
        expect(values).not.toHaveProperty('calendar_id')
        expect(values).not.toHaveProperty('send_updates')
      }
      if (operation.startsWith('list_')) {
        expect(values.page_size).toBe(100)
        expect(kind.getDataSchema({}).properties.items.type).toBe('array')
      } else if (
        ['create_event', 'update_event', 'delete_event'].includes(operation)
      ) {
        expect(values.send_updates).toBe('all')
        expect(wrapper.text()).toContain('googleCalendar.notificationsHelp')
      }
    }
  )

  test.each(operations)(
    'new database %s renders and permits integration editing',
    async (operation) => {
      const type = `google_calendar_${operation}`
      const kind = testApp.getRegistry().get('databaseWorkflowActionType', type)
      const action = { type, ...kind.getNewActionValues() }
      const wrapper = await testApp.mount(DatabaseWorkflowActionWithService, {
        props: {
          database: application,
          workflowAction: action,
          defaultValues: action,
        },
        global: {
          provide: {
            formulaComponent: { template: '<input />' },
            dataProvidersAllowed: [],
          },
        },
      })
      await flushPromises()
      expect(wrapper.text()).toContain('googleCalendar.account')
      expect(
        wrapper.findComponent(IntegrationDropdown).props('allowEditing')
      ).toBe(true)
    }
  )

  test.each([false, true])(
    'integration editing follows its explicit prop: %s',
    async (allowIntegrationEditing) => {
      const wrapper = await testApp.mount(GoogleCalendarServiceForm, {
        props: {
          application,
          service: {},
          allowIntegrationEditing,
          serviceType: testApp
            .getRegistry()
            .get('service', 'google_calendar_get_event'),
        },
        global: {
          provide: {
            formulaComponent: { template: '<input />' },
            dataProvidersAllowed: [],
          },
        },
      })
      expect(
        wrapper.findComponent(IntegrationDropdown).props('allowEditing')
      ).toBe(allowIntegrationEditing)
    }
  )

  test('Calendar consent requests only the selected Calendar service on the existing Google account', async () => {
    const integration = {
      id: 9,
      name: 'Google',
      type: 'google',
      connected: true,
      scopes: ['https://www.googleapis.com/auth/gmail.send'],
      account_email: 'user@example.com',
    }
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration,
    })
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: true })
    const wrapper = await testApp.mount(GoogleCalendarServiceForm, {
      props: {
        application,
        serviceType: testApp
          .getRegistry()
          .get('service', 'google_calendar_get_event'),
        defaultValues: { integration_id: 9 },
        service: {
          type: 'google_calendar_get_event',
          required_scopes: ['https://www.googleapis.com/auth/calendar.events'],
        },
      },
      global: {
        provide: {
          formulaComponent: { template: '<input />' },
          dataProvidersAllowed: [],
        },
      },
    })
    await flushPromises()
    const consent = wrapper.findComponent(OAuthAccountForm)
    expect(consent.exists()).toBe(true)
    expect(consent.props('serviceTypes')).toEqual(['google_calendar_get_event'])
    expect(consent.props('defaultValues').id).toBe(9)
  })
})
