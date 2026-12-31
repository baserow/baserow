import { vi } from 'vitest'
import { reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import MockAdapter from 'axios-mock-adapter'

import DataSourceTestForm from '@baserow/modules/builder/components/dataSource/DataSourceTestForm'
import { DataProviderType } from '@baserow/modules/core/dataProviderTypes'

const SampleDataModalStub = {
  name: 'SampleDataModal',
  props: {
    sampleData: { type: [Object, Array, String], default: null },
    title: { type: String, default: '' },
    subtitle: { type: String, default: '' },
  },
  methods: { show() {} },
  template: '<div class="sample-data-modal-stub" />',
}

describe('DataSourceTestForm', () => {
  let mock = null
  let store = null

  beforeEach(() => {
    const { $store, $client } = useNuxtApp()
    store = $store
    mock = new MockAdapter($client, { onNoMatch: 'throwException' })
    vi.spyOn(
      DataProviderType,
      'getAllDataSourceDispatchContext'
    ).mockReturnValue({ page_parameter: { id: 1 } })
  })

  afterEach(() => {
    mock.restore()
    vi.restoreAllMocks()
  })

  const mountComponent = (page, extraProps = {}, provide = {}) =>
    mountSuspended(DataSourceTestForm, {
      props: { dataSource: page.dataSources[0], page, ...extraProps },
      global: {
        provide: { applicationContext: { builder: { id: 1 } }, ...provide },
        stubs: { SampleDataModal: SampleDataModalStub },
      },
    })

  const createPage = (sampleData) => ({
    id: 42,
    dataSources: [
      {
        id: 7,
        name: 'Products',
        type: 'local_baserow_get_row',
        sample_data: sampleData,
      },
    ],
    _: {},
  })

  test('asks to test a data source that has no sample data', async () => {
    const wrapper = await mountComponent(createPage(null))

    expect(wrapper.find('.data-source-test-form__code').exists()).toBe(false)
    expect(wrapper.find('.data-source-test-form__empty').text()).toBe(
      'dataSourceTestForm.testDescription'
    )
    expect(wrapper.text()).toContain('dataSourceTestForm.buttonLabelTest')
  })

  test('shows the sample data of a successful test', async () => {
    const page = createPage(null)
    mock
      .onPost('builder/data-source/7/simulate-dispatch/', {
        metadata: { page_parameter: { id: 1 } },
      })
      .replyOnce(200, {
        ...page.dataSources[0],
        sample_data: { data: { name: 'Lamp' }, status: 200 },
      })

    const wrapper = await mountComponent(page)
    await wrapper.find('button').trigger('click')
    await flushPromises()

    // The modal passes the data source from the store, which the test updated.
    await wrapper.setProps({
      dataSource: store.getters['dataSource/getPageDataSourceById'](page, 7),
    })

    // One row shows as its fields and values first.
    const fields = wrapper.find('.data-source-test-form__fields')
    expect(fields.find('th').text()).toBe('name')
    expect(fields.find('td').text()).toBe('Lamp')
    expect(wrapper.find('.data-source-test-form__code').exists()).toBe(false)

    // The JSON view shows the data as it is.
    await wrapper.findAll('.segment-control__button')[1].trigger('click')
    const code = wrapper.find('.data-source-test-form__code')
    expect(JSON.parse(code.text())).toEqual({ name: 'Lamp' })
    expect(code.classes()).not.toContain('data-source-test-form__code--error')
    expect(wrapper.text()).toContain('dataSourceTestForm.succeeded')
    expect(wrapper.text()).toContain('dataSourceTestForm.buttonLabelTestAgain')
  })

  test('shows the error of a failed test', async () => {
    const page = createPage({ data: { name: 'Lamp' }, status: 200 })
    mock.onPost('builder/data-source/7/simulate-dispatch/').replyOnce(400, {
      error: 'ERROR_SERVICE_IMPROPERLY_CONFIGURED',
      detail: 'Row 999 does not exist.',
    })

    const wrapper = await mountComponent(page)
    await wrapper.find('button').trigger('click')
    await flushPromises()

    const code = wrapper.find('.data-source-test-form__code')
    expect(code.text()).toBe('Row 999 does not exist.')
    expect(code.classes()).toContain('data-source-test-form__code--error')
    expect(wrapper.text()).toContain('dataSourceTestForm.failed')
  })

  test('shows the error a test stored with what it received', async () => {
    const page = createPage(null)
    page.dataSources[0] = {
      ...page.dataSources[0],
      type: 'http_get',
      returns_list: true,
    }
    mock.onPost('builder/data-source/7/simulate-dispatch/').replyOnce(200, {
      ...page.dataSources[0],
      sample_data: {
        data: {
          results: [],
          has_next_page: false,
          response: { id: 1 },
          error: 'Expected a list as the response, got dict.',
        },
      },
    })

    const wrapper = await mountComponent(page)
    await wrapper.find('button').trigger('click')
    await flushPromises()

    const code = wrapper.find('.data-source-test-form__code')
    expect(code.text()).toBe('Expected a list as the response, got dict.')
    expect(code.classes()).toContain('data-source-test-form__code--error')
    expect(wrapper.text()).toContain('dataSourceTestForm.failed')
  })

  test('runs beforeTest first, and skips the test when it says so', async () => {
    const page = createPage(null)
    const calls = []
    mock.onPost('builder/data-source/7/simulate-dispatch/').reply(() => {
      calls.push('test')
      return [200, page.dataSources[0]]
    })

    const allowed = await mountComponent(page, {
      beforeTest: async () => {
        calls.push('save')
        return true
      },
    })
    await allowed.find('button').trigger('click')
    await flushPromises()
    expect(calls).toEqual(['save', 'test'])

    calls.length = 0
    const refused = await mountComponent(page, {
      beforeTest: async () => false,
    })
    await refused.find('button').trigger('click')
    await flushPromises()
    expect(calls).toEqual([])
  })

  test('shows the error of a failed save before the test', async () => {
    const page = createPage(null)
    const wrapper = await mountComponent(page, {
      beforeTest: () =>
        Promise.reject({ response: { data: { detail: 'Invalid timeout.' } } }),
    })
    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(wrapper.find('.data-source-test-form__code').text()).toBe(
      'Invalid timeout.'
    )
  })

  test('shows why the save before the test refused a value', async () => {
    const page = createPage(null)
    mock.onPatch('builder/data-source/7/').replyOnce(400, {
      error: 'ERROR_REQUEST_BODY_VALIDATION',
      detail: {
        query: [
          {
            detail: 'Only SELECT queries are allowed.',
            code: 'invalid_query',
          },
        ],
      },
    })
    const wrapper = await mountComponent(page, {
      beforeTest: () =>
        useNuxtApp().$client.patch('builder/data-source/7/', {}),
    })
    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(wrapper.find('.data-source-test-form__code').text()).toBe(
      'Only SELECT queries are allowed.'
    )
  })

  test('shows a shared test without a button of its own', async () => {
    const page = createPage(null)
    const dataSourceTest = reactive({
      isLoading: false,
      error: null,
      hasSampleData: true,
      sampleData: [{ id: 1 }],
      test: vi.fn(),
    })

    const wrapper = await mountComponent(
      page,
      { showButton: false },
      { dataSourceTest }
    )

    expect(wrapper.text()).not.toContain('dataSourceTestForm.buttonLabel')
    expect(wrapper.find('.data-source-test-form__table td').text()).toBe('1')
  })

  test('shows a list of rows as a table, with every column', async () => {
    const page = createPage(null)
    const dataSourceTest = reactive({
      isLoading: false,
      error: null,
      hasSampleData: true,
      sampleData: [
        { id: 2, name: 'Desk', tags: ['oak'] },
        { id: 1, name: null, price: 9.5 },
      ],
      test: vi.fn(),
    })

    const wrapper = await mountComponent(
      page,
      { showButton: false },
      { dataSourceTest }
    )

    const table = wrapper.find('.data-source-test-form__table')
    expect(table.findAll('thead th').map((th) => th.text())).toEqual([
      'id',
      'name',
      'tags',
      'price',
    ])
    const rows = table
      .findAll('tbody tr')
      .map((row) => row.findAll('td').map((td) => td.text()))
    expect(rows).toEqual([
      ['2', 'Desk', '["oak"]', 'null'],
      ['1', 'null', 'null', '9.5'],
    ])
    expect(table.find('thead th').classes()).toContain(
      'data-source-test-form__cell--number'
    )
    expect(table.findAll('tbody td')[5].classes()).toContain(
      'data-source-test-form__cell--null'
    )
    expect(
      wrapper.find('.data-source-test-form__table-footer').text()
    ).toContain('dataSourceTestForm.rowCount')
  })

  test('keeps showing the last result while a test runs', async () => {
    const page = createPage(null)
    const dataSourceTest = reactive({
      isLoading: false,
      error: null,
      hasSampleData: true,
      sampleData: { id: 1 },
      test: vi.fn(),
    })
    const wrapper = await mountComponent(
      page,
      { showButton: false },
      { dataSourceTest }
    )

    // Saving the form switches the data source to a list before the test
    // fills its sample data.
    dataSourceTest.isLoading = true
    dataSourceTest.sampleData = undefined
    await flushPromises()

    expect(wrapper.find('.data-source-test-form__fields').exists()).toBe(true)
    expect(wrapper.find('.data-source-test-form__code').exists()).toBe(false)

    dataSourceTest.sampleData = [{ id: 1 }, { id: 2 }]
    dataSourceTest.isLoading = false
    await flushPromises()

    expect(
      wrapper.findAll('.data-source-test-form__table tbody tr')
    ).toHaveLength(2)
  })

  test('shows data that is not rows as JSON, without a toggle', async () => {
    const page = createPage(null)
    const dataSourceTest = reactive({
      isLoading: false,
      error: null,
      hasSampleData: true,
      sampleData: 'plain text',
      test: vi.fn(),
    })

    const wrapper = await mountComponent(
      page,
      { showButton: false },
      { dataSourceTest }
    )

    expect(wrapper.find('.segment-control').exists()).toBe(false)
    expect(wrapper.find('.data-source-test-form__code').text()).toBe(
      '"plain text"'
    )
  })
})
