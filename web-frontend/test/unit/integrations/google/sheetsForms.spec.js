import { nextTick } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import DatabaseFormulaInput from '@baserow/modules/database/components/field/DatabaseFormulaInput'
import AutomationBuilderFormulaInput from '@baserow/modules/automation/components/AutomationBuilderFormulaInput'
import ApplicationBuilderFormulaInput from '@baserow/modules/builder/components/ApplicationBuilderFormulaInput'
import GoogleSheetsServiceForm from '@baserow/modules/integrations/google/components/GoogleSheetsServiceForm'
import DataSourceForm from '@baserow/modules/builder/components/dataSource/DataSourceForm'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import Dropdown from '@baserow/modules/core/components/Dropdown'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'

describe('Google Sheets configuration', () => {
  let testApp
  let application
  beforeEach(async () => {
    testApp = new TestApp()
    await testApp.store.dispatch('application/forceCreate', {
      id: 100,
      type: 'database',
      name: 'Database',
      workspace: { id: 1 },
      tables: [],
    })
    application = testApp.store.getters['application/get'](100)
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([
    'google_sheets_append_rows',
    'google_sheets_list_rows',
    'google_sheets_delete_rows',
  ])('renders relevant formulas and options for %s', async (type) => {
    const wrapper = await testApp.mount(GoogleSheetsServiceForm, {
      props: { application, service: { type }, defaultValues: {} },
      global: {
        provide: {
          formulaComponent: {
            props: ['rawValueToFormula'],
            template: '<input />',
          },
          dataProvidersAllowed: [],
        },
      },
    })
    expect(wrapper.html()).toMatchSnapshot()
  })

  test('Builder owns the saved account and Sheets consent follows its selection', async () => {
    testApp.mock
      .onGet('/integrations/oauth/google/config/')
      .reply(200, { configured: true })
    await testApp.store.dispatch('application/forceCreate', {
      id: 101,
      type: 'builder',
      name: 'Builder',
      pages: [],
      workspace: { id: 1 },
    })
    const builder = testApp.store.getters['application/get'](101)
    const integrations = [9, 10].map((id) => ({
      id,
      name: `Account ${id}`,
      type: 'google',
      connected: true,
      account_email: `account${id}@example.com`,
      scopes: [],
    }))
    for (const integration of integrations) {
      await testApp.store.dispatch('integration/forceCreate', {
        application: builder,
        integration,
      })
    }
    const source = {
      id: 1,
      type: 'google_sheets_read_range',
      name: 'Read range',
      integration_id: 9,
      required_scopes: [
        'https://www.googleapis.com/auth/spreadsheets.readonly',
      ],
      spreadsheet: { formula: "'abc'" },
      worksheet: { formula: "'Tab'" },
      cell_range: { formula: "'A1'" },
    }
    const wrapper = await testApp.mount(DataSourceForm, {
      props: {
        builder,
        page: { id: 20, builder: builder.id },
        dataSource: source,
        defaultValues: source,
        integrations,
        create: false,
      },
      global: {
        provide: {
          applicationContext: {},
          formulaComponent: { template: '<input />' },
          dataProvidersAllowed: [],
        },
      },
    })
    expect(wrapper.findAllComponents(IntegrationDropdown)).toHaveLength(1)
    expect(
      wrapper.findComponent(OAuthAccountForm).props('defaultValues').id
    ).toBe(9)
    const dropdown = wrapper.findComponent(IntegrationDropdown)
    await dropdown.find('.dropdown__selected').trigger('click')
    await dropdown
      .findAll('.select__item-link')
      .find((item) => item.text().includes('Account 10'))
      .trigger('click')
    await nextTick()
    expect(dropdown.find('.dropdown__selected-text').text()).toContain(
      'Account 10'
    )
    expect(wrapper.vm.getFormValues().integration_id).toBe(10)
    expect(
      wrapper.findComponent(OAuthAccountForm).props('defaultValues').id
    ).toBe(10)
  })

  test('standalone action forms still save their own account selection', async () => {
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration: {
        id: 9,
        name: 'Account',
        type: 'google',
        connected: true,
        scopes: [],
      },
    })
    const wrapper = await testApp.mount(GoogleSheetsServiceForm, {
      props: {
        application,
        service: { type: 'google_sheets_append_rows' },
        defaultValues: { integration_id: 9 },
      },
      global: {
        provide: {
          formulaComponent: { template: '<input />' },
          dataProvidersAllowed: [],
        },
      },
    })
    expect(wrapper.findAllComponents(IntegrationDropdown)).toHaveLength(1)
    expect(wrapper.vm.getFormValues().integration_id).toBe(9)
  })

  test.each([
    [
      'database',
      DatabaseFormulaInput,
      'google_sheets_clear_range',
      'worksheet',
      '#gid=0',
    ],
    [
      'automation',
      AutomationBuilderFormulaInput,
      'google_sheets_read_range',
      'worksheet',
      '#gid=0',
    ],
    [
      'builder',
      ApplicationBuilderFormulaInput,
      'google_sheets_delete_rows',
      'worksheet_id',
      '0',
    ],
  ])(
    'the %s worksheet picker preserves ID zero across mode changes',
    async (_, formulaComponent, type, field, rawId) => {
      await testApp.store.dispatch('integration/forceCreate', {
        application,
        integration: {
          id: 9,
          name: 'Account',
          type: 'google',
          connected: true,
          scopes: [],
        },
      })
      testApp.mock
        .onGet('/integrations/oauth/google/9/worksheets/')
        .reply(200, [
          { sheetId: 0, title: 'First tab' },
          { sheetId: 42, title: 'Second tab' },
        ])
      const wrapper = await testApp.mount(GoogleSheetsServiceForm, {
        props: {
          application,
          service: { type },
          defaultValues: {
            integration_id: 9,
            spreadsheet: { mode: 'simple', formula: '' },
            [field]: { mode: 'simple', formula: '' },
          },
        },
        global: {
          provide: {
            formulaComponent,
            applicationContext: {},
            dataProvidersAllowed: [],
          },
        },
      })
      await wrapper.get('.formula-input-field__raw-input input').setValue('abc')
      const picker = wrapper.get('.formula-input-field__raw-input .dropdown')
      await picker.get('.dropdown__selected').trigger('click')
      await flushPromises()
      // Loading the tabs on the first open must not close the list again.
      expect(
        wrapper
          .findAllComponents(Dropdown)
          .find((dropdown) => picker.element.contains(dropdown.element)).vm.open
      ).toBe(true)
      await picker
        .findAll('.select__item-link')
        .find((item) => item.text().includes('First tab'))
        .trigger('click')
      expect(picker.get('.dropdown__selected-text').text()).toBe('First tab')
      const lastValue = () => wrapper.emitted('values-changed').at(-1)[0][field]
      expect(lastValue()).toMatchObject({ mode: 'raw', formula: rawId })
      await wrapper
        .get('.integration-formula-picker .integration-formula-picker__toggle')
        .trigger('click')
      await flushPromises()
      expect(lastValue()).toMatchObject({ mode: 'simple', formula: '0' })
      expect(
        wrapper.find('.formula-input-field__raw-input .dropdown').exists()
      ).toBe(false)
      await wrapper
        .get('.integration-formula-picker .integration-formula-picker__toggle')
        .trigger('click')
      await flushPromises()
      expect(lastValue()).toMatchObject({ mode: 'raw', formula: rawId })
      expect(
        wrapper
          .get('.formula-input-field__raw-input .dropdown__selected-text')
          .text()
      ).toBe('First tab')
    }
  )

  test('a dynamic spreadsheet keeps manual worksheet input and skips discovery', async () => {
    await testApp.store.dispatch('integration/forceCreate', {
      application,
      integration: {
        id: 9,
        name: 'Account',
        type: 'google',
        connected: true,
        scopes: [],
      },
    })
    const wrapper = await testApp.mount(GoogleSheetsServiceForm, {
      props: {
        application,
        service: { type: 'google_sheets_clear_range' },
        defaultValues: {
          integration_id: 9,
          spreadsheet: { mode: 'advanced', formula: "concat('a','bc')" },
          worksheet: { mode: 'raw', formula: '0' },
        },
      },
      global: {
        provide: {
          formulaComponent: DatabaseFormulaInput,
          dataProvidersAllowed: [],
        },
      },
    })
    const raw = wrapper.get('.formula-input-field__raw-input input')
    expect(raw.element.value).toBe('0')
    await raw.setValue('2026')
    expect(wrapper.emitted('values-changed').at(-1)[0].worksheet).toMatchObject(
      {
        mode: 'raw',
        formula: '2026',
      }
    )
    expect(
      testApp.mock.history.get.some(({ url }) => url.includes('/worksheets/'))
    ).toBe(false)
  })

  test('write scopes satisfy read services and preserve independent Gmail consent', () => {
    const kind = testApp._app.$registry.get('integration', 'google')
    const integration = {
      connected: true,
      scopes: ['https://www.googleapis.com/auth/spreadsheets'],
    }
    expect(
      kind.getMissingScopes(integration, {
        required_scopes: [
          'https://www.googleapis.com/auth/spreadsheets.readonly',
        ],
      })
    ).toEqual([])
    expect(
      kind.getMissingScopes(integration, {
        required_scopes: ['https://www.googleapis.com/auth/gmail.send'],
      })
    ).toEqual(['https://www.googleapis.com/auth/gmail.send'])
  })

  test('uses the service type passed by data source forms', async () => {
    const wrapper = await testApp.mount(GoogleSheetsServiceForm, {
      props: {
        application,
        service: { id: 12 },
        serviceType: testApp._app.$registry.get(
          'service',
          'google_sheets_read_range'
        ),
      },
      global: {
        provide: {
          formulaComponent: { template: '<input />' },
          dataProvidersAllowed: [],
        },
      },
    })
    expect(wrapper.text()).toContain('googleSheets.cell_range')
    expect(wrapper.text()).not.toContain('googleSheets.values')
  })
})

describe('Sheets database formula outputs', () => {
  test('exposes actual append ranges and counts before configuring the action', async () => {
    const testApp = new TestApp()
    try {
      const kind = testApp._app.$registry.get(
        'databaseWorkflowActionType',
        'google_sheets_append_rows'
      )
      expect(
        kind.baselineDataSchema.properties.updates.properties.updatedRange.type
      ).toBe('string')
      expect(kind.baselineDataSchema.properties.lastRow.type).toBe('number')
    } finally {
      await testApp.afterEach()
    }
  })
})
