import DatabaseFormulaInput from '@baserow/modules/database/components/field/DatabaseFormulaInput'
import Dropdown from '@baserow/modules/core/components/Dropdown'
import { flushPromises } from '@vue/test-utils'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'
import { TestApp } from '@baserow/test/helpers/testApp'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import DatabaseWorkflowActionWithService from '@baserow/modules/database/components/field/DatabaseWorkflowActionWithService'
import GoogleForm from '@baserow/modules/integrations/google/components/GoogleForm'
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

  test('the open calendar picker follows grants and reconnections on the same integration', async () => {
    const integration = {
      id: 9,
      type: 'google',
      name: 'Work',
      client_mode: 'custom',
      client_id: 'client',
      has_client_secret: true,
      connected: true,
      scopes: [],
    }
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration,
    })
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: true })
    const url = '/integrations/google/9/calendars/'
    testApp.mock
      .onGet(url)
      .replyOnce(200, [{ id: 'old', name: 'Old calendar' }])
    testApp.mock.onGet(url).reply(200, [{ id: 'new', name: 'New calendar' }])
    const wrapper = await testApp.mount(GoogleCalendarServiceForm, {
      props: {
        application,
        serviceType: testApp
          .getRegistry()
          .get('service', 'google_calendar_get_event'),
        defaultValues: { integration_id: 9 },
        service: {},
      },
      global: {
        provide: {
          formulaComponent: DatabaseFormulaInput,
          dataProvidersAllowed: [],
        },
      },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('googleCalendar.grantAccess')
    const settings = await testApp.mount(GoogleForm, {
      props: {
        application,
        defaultValues: integration,
        serviceTypes: wrapper
          .findComponent(IntegrationDropdown)
          .props('serviceTypes'),
      },
    })
    await flushPromises()
    testApp.mock.onPost('/integrations/oauth/google/start/').reply(200, {
      authorization_url: 'https://example.com/authorize?state=grant',
    })
    const popup = vi
      .spyOn(window, 'open')
      .mockReturnValue({ location: {}, close: vi.fn() })
    try {
      const signingIn = settings.findComponent(OAuthAccountForm).vm.signIn()
      await flushPromises()
      expect(
        JSON.parse(testApp.mock.history.post[0].data).service_types
      ).toEqual(['google_calendar_get_event', 'google_calendar_list_calendars'])
      // Both the editor and the popup can outlive an application list refresh.
      await testApp.store.dispatch('application/forceSetAll', {
        applications: [{ ...application, integrations: [{ ...integration }] }],
      })
      application = testApp.store.getters['application/get'](application.id)
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: window.location.origin,
          data: {
            type: 'baserow-google-oauth',
            state: 'grant',
            created: false,
            integration: {
              ...integration,
              connected_at: '2026-12-17T10:00:00Z',
              scopes: [
                'https://www.googleapis.com/auth/calendar.events',
                'https://www.googleapis.com/auth/calendar.calendarlist.readonly',
              ],
            },
          },
        })
      )
      await signingIn
    } finally {
      popup.mockRestore()
    }
    await flushPromises()
    expect(wrapper.text()).not.toContain('googleCalendar.grantAccess')
    expect(wrapper.text()).toContain('Old calendar')
    expect(application.integrations[0].connected_at).toBe(
      '2026-12-17T10:00:00Z'
    )
    await testApp.store.dispatch('integration/forceUpdate', {
      application,
      integration,
      values: { connected_at: '2026-12-17T10:05:00Z' },
    })
    await flushPromises()
    expect(wrapper.text()).toContain('New calendar')
    expect(wrapper.text()).not.toContain('Old calendar')
  })

  test('the database picker saves a raw ID and keeps it when switching to a formula', async () => {
    const integration = {
      id: 9,
      type: 'google',
      name: 'Work',
      connected: true,
      scopes: [
        'https://www.googleapis.com/auth/calendar.events',
        'https://www.googleapis.com/auth/calendar.calendarlist.readonly',
      ],
    }
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration,
    })
    testApp.mock
      .onGet('/integrations/google/9/calendars/')
      .reply(200, [{ id: 'team@example.com', name: 'Team' }])
    const wrapper = await testApp.mount(GoogleCalendarServiceForm, {
      props: {
        application,
        serviceType: testApp
          .getRegistry()
          .get('service', 'google_calendar_get_event'),
        defaultValues: {
          integration_id: 9,
          calendar_id: { formula: '', mode: 'simple' },
        },
        service: { type: 'google_calendar_get_event' },
      },
      global: {
        provide: {
          formulaComponent: DatabaseFormulaInput,
          dataProvidersAllowed: [],
        },
      },
    })
    await flushPromises()
    const field = wrapper.findComponent(DatabaseFormulaInput)
    const dropdown = field.findComponent(Dropdown)
    expect(dropdown.text()).toContain('Team')
    dropdown.vm.$emit('input', 'team@example.com')
    await flushPromises()
    expect(wrapper.vm.getFormValues().calendar_id).toMatchObject({
      formula: 'team@example.com',
      mode: 'raw',
    })
    await field.find('.formula-input-field__mode-toggle').trigger('click')
    await flushPromises()
    expect(wrapper.vm.getFormValues().calendar_id).toMatchObject({
      formula: "'team@example.com'",
      mode: 'simple',
    })
  })

  test.each(['simple', 'raw'])(
    'switching accounts in %s mode only loads calendars for a picker',
    async (mode) => {
      for (const id of [9, 10]) {
        await testApp.store.dispatch('integration/forceCreate', {
          application,
          integration: {
            id,
            type: 'google',
            name: String(id),
            connected: true,
            scopes: [
              'https://www.googleapis.com/auth/calendar.events',
              'https://www.googleapis.com/auth/calendar.calendarlist.readonly',
            ],
          },
        })
      }
      let resolveFirst
      testApp.mock.onGet('/integrations/google/9/calendars/').reply(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve
          })
      )
      testApp.mock
        .onGet('/integrations/google/10/calendars/')
        .reply(200, [{ id: 'new', name: 'New calendar' }])
      const calendar = { mode, formula: mode === 'raw' ? 'old' : "'old'" }
      const wrapper = await testApp.mount(GoogleCalendarServiceForm, {
        props: {
          application,
          serviceType: testApp
            .getRegistry()
            .get('service', 'google_calendar_get_event'),
          defaultValues: { integration_id: 9, calendar_id: calendar },
          service: {},
        },
        global: {
          provide: {
            formulaComponent: DatabaseFormulaInput,
            dataProvidersAllowed: [],
          },
        },
      })
      await flushPromises()
      wrapper
        .findComponent(IntegrationDropdown)
        .vm.$emit('update:modelValue', 10)
      await flushPromises()
      if (mode === 'simple') {
        expect(testApp.mock.history.get).toHaveLength(0)
        expect(wrapper.vm.getFormValues().calendar_id).toEqual(calendar)
      } else {
        resolveFirst([200, [{ id: 'old', name: 'Old calendar' }]])
        await flushPromises()
        expect(wrapper.vm.getFormValues().calendar_id.formula).toBe('primary')
        expect(wrapper.text()).toContain('New calendar')
        expect(wrapper.text()).not.toContain('Old calendar')
      }
    }
  )

  test.each(['simple', 'raw'])(
    'Calendar consent in %s mode only requests the permissions used by the form',
    async (mode) => {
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
          defaultValues: {
            integration_id: 9,
            calendar_id: {
              mode,
              formula: mode === 'raw' ? 'primary' : "'primary'",
            },
          },
          service: {
            type: 'google_calendar_get_event',
            required_scopes: [
              'https://www.googleapis.com/auth/calendar.events',
            ],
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
      expect(consent.props('serviceTypes')).toEqual(
        mode === 'raw'
          ? ['google_calendar_get_event', 'google_calendar_list_calendars']
          : ['google_calendar_get_event']
      )
      expect(consent.props('defaultValues').id).toBe(9)
    }
  )
})
