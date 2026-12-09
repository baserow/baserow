import { defineComponent, inject } from 'vue'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'
import { useNuxtApp } from '#app'
import { createFormulaData } from '@baserow/modules/builder/utils/formulaData'

import PostgreSQLQueryServiceForm, {
  formatSQL,
} from '@baserow/modules/integrations/postgresql/components/services/PostgreSQLQueryServiceForm'
import { PostgreSQLQueryServiceType } from '@baserow/modules/integrations/postgresql/serviceTypes'

const FormGroupStub = defineComponent({
  name: 'FormGroup',
  props: {
    label: { type: String, required: false, default: '' },
    errorMessage: { type: String, required: false, default: '' },
  },
  template: `<div class="form-group-stub" :data-label="label" :data-error="errorMessage">
    <slot name="after-label" /><slot />
  </div>`,
})

const QueryEditorStub = defineComponent({
  name: 'PostgreSQLQueryEditor',
  props: {
    query: { type: String, default: '' },
    parameters: { type: Array, default: () => [] },
  },
  emits: ['update:query', 'update:parameters'],
  template: '<div class="query-editor-stub"><slot name="footer" /></div>',
})

const showTestValues = vi.fn()
const hideTestValues = vi.fn()

const TestValuesStub = defineComponent({
  name: 'PostgreSQLQueryTestValues',
  props: {
    rows: { type: Array, default: () => [] },
    typed: { type: Object, default: () => ({}) },
    loading: { type: Boolean, default: false },
  },
  emits: ['run', 'run-empty'],
  methods: { show: showTestValues, hide: hideTestValues },
  template: '<div class="test-values-stub" />',
})

async function mountForm(defaultValues = {}, service = null, provide = {}) {
  return await mountSuspended(PostgreSQLQueryServiceForm, {
    props: { defaultValues, service },
    global: {
      stubs: {
        FormGroup: FormGroupStub,
        PostgreSQLQueryEditor: QueryEditorStub,
        PostgreSQLQueryTestValues: TestValuesStub,
      },
      mocks: { $t: (key) => key },
      provide,
    },
  })
}

const findButton = (wrapper, label) =>
  wrapper.findAll('button').find((button) => button.text().includes(label))

describe('PostgreSQLQueryServiceForm', () => {
  test('edits the query and its values in the editor', async () => {
    const parameters = [
      { key: 'value_1', value: { formula: "'Ada'", mode: 'simple' } },
    ]
    const wrapper = await mountForm({
      query: 'select :value_1',
      parameters,
    })
    await flushPromises()

    const editor = wrapper.findComponent(QueryEditorStub)
    expect(editor.props('query')).toBe('select :value_1')
    expect(editor.props('parameters')).toMatchObject(parameters)

    editor.vm.$emit('update:query', 'select :value_1, 2')
    await flushPromises()
    expect(wrapper.emitted('values-changed').at(-1)[0]).toMatchObject({
      query: 'select :value_1, 2',
    })
  })

  test('refuses a value inside quotes', async () => {
    const wrapper = await mountForm({
      query: "select * from t where name like '%:value_1%'",
      parameters: [{ key: 'value_1', value: { formula: '', mode: 'simple' } }],
    })
    await flushPromises()

    expect(wrapper.find('.postgresql-query-form__error').text()).toBe(
      'postgresqlQueryServiceForm.valueInText'
    )
  })

  test('choosing a list sets returns_list', async () => {
    const wrapper = await mountForm({ returns_list: false, query: '' })
    await flushPromises()

    const segments = wrapper.findAll('.segment-control__button')
    expect(segments.map((segment) => segment.text())).toEqual([
      'postgresqlQueryServiceForm.oneRow',
      'postgresqlQueryServiceForm.listOfRows',
    ])
    await segments[1].trigger('click')
    await flushPromises()

    expect(wrapper.emitted('values-changed').at(-1)[0]).toMatchObject({
      returns_list: true,
    })
  })

  test('formats the query', async () => {
    const wrapper = await mountForm({
      query:
        "select id, name from customers where id = :id and name like '%a%'",
    })
    await flushPromises()

    await findButton(wrapper, 'postgresqlQueryServiceForm.format').trigger(
      'click'
    )
    // The formatter is loaded on first use, which can take a while on CI.
    await vi.waitFor(() => expect(wrapper.vm.values.query).toMatch(/^SELECT/), {
      timeout: 10000,
    })

    expect(wrapper.vm.values.query).toBe(
      [
        'SELECT',
        '  id,',
        '  name',
        'FROM',
        '  customers',
        'WHERE',
        '  id = :id',
        "  AND name LIKE '%a%'",
      ].join('\n')
    )
  })

  test('says why the columns of the saved query are unknown', async () => {
    const wrapper = await mountForm(
      { query: 'select * from nope' },
      {
        type: 'postgresql_query',
        columns_error: 'PostgreSQL: relation "nope" does not exist',
      }
    )
    await flushPromises()

    expect(wrapper.findAll('.postgresql-query-form__error')).toHaveLength(1)
    expect(wrapper.find('.postgresql-query-form__error').text()).toBe(
      'PostgreSQL: relation "nope" does not exist'
    )
  })
})

describe('PostgreSQLQueryServiceForm rows without an id', () => {
  const savedService = (columns) => ({
    type: 'postgresql_query',
    columns_error: '',
    schema: {
      type: 'array',
      items: {
        properties: Object.fromEntries(
          [...columns, ...(columns.includes('id') ? [] : ['_id'])].map(
            (name) => [name, { type: 'string' }]
          )
        ),
      },
    },
  })

  test('warns that a list without an id column is found by position', async () => {
    const wrapper = await mountForm(
      { query: 'select name from customers', returns_list: true },
      savedService(['name'])
    )
    await flushPromises()

    expect(wrapper.find('.postgresql-query-form__warning').text()).toBe(
      'postgresqlQueryServiceForm.noIdColumn'
    )
  })

  test('says an ORDER BY only keeps the position until rows change', async () => {
    const wrapper = await mountForm(
      {
        query:
          "select name from customers where note <> 'order by' order by name",
        returns_list: true,
      },
      savedService(['name'])
    )
    await flushPromises()

    expect(wrapper.find('.postgresql-query-form__warning').text()).toBe(
      'postgresqlQueryServiceForm.noIdColumnOrdered'
    )
  })

  test('does not warn with an id column, or for one row', async () => {
    let wrapper = await mountForm(
      { query: 'select id, name from customers', returns_list: true },
      savedService(['id', 'name'])
    )
    await flushPromises()
    expect(wrapper.find('.postgresql-query-form__warning').exists()).toBe(false)

    wrapper = await mountForm(
      { query: 'select name from customers', returns_list: false },
      savedService(['name'])
    )
    await flushPromises()
    expect(wrapper.find('.postgresql-query-form__warning').exists()).toBe(false)
  })
})

describe('PostgreSQLQueryServiceForm test values', () => {
  const pageParameter = {
    formula: "get('page_parameter.city')",
    mode: 'simple',
  }

  const mountWithTest = async (
    formula,
    query = 'select * from customers where city = :value_1'
  ) => {
    showTestValues.mockClear()
    hideTestValues.mockClear()
    const dataSourceTest = { isLoading: false, test: vi.fn() }
    const wrapper = await mountForm(
      { query, parameters: [{ key: 'value_1', value: formula }] },
      null,
      { dataSourceTest }
    )
    await flushPromises()
    return { wrapper, dataSourceTest }
  }

  const clickTest = async (wrapper) => {
    await findButton(wrapper, 'postgresqlQueryServiceForm.test').trigger(
      'click'
    )
    await flushPromises()
  }

  test('runs at once when the query has no values', async () => {
    const { wrapper, dataSourceTest } = await mountWithTest(
      pageParameter,
      'select * from customers'
    )

    await clickTest(wrapper)

    expect(showTestValues).not.toHaveBeenCalled()
    expect(dataSourceTest.test).toHaveBeenCalledWith()
  })

  test('asks for the values even when every one has something', async () => {
    const { wrapper, dataSourceTest } = await mountWithTest({
      formula: "'London'",
      mode: 'simple',
    })

    await clickTest(wrapper)

    expect(showTestValues).toHaveBeenCalledTimes(1)
    expect(dataSourceTest.test).not.toHaveBeenCalled()
    expect(wrapper.findComponent(TestValuesStub).props('rows')).toMatchObject([
      { key: 'value_1', text: 'London', empty: false },
    ])
  })

  test('asks for the values when one has nothing', async () => {
    const { wrapper, dataSourceTest } = await mountWithTest(pageParameter)

    await clickTest(wrapper)

    expect(showTestValues).toHaveBeenCalledTimes(1)
    expect(dataSourceTest.test).not.toHaveBeenCalled()
    expect(wrapper.findComponent(TestValuesStub).props('rows')).toMatchObject([
      { key: 'value_1', text: '', empty: true },
    ])
  })

  test('reads the values, their names and their source from the data of the form', async () => {
    showTestValues.mockClear()
    const pageParameterProvider = {
      type: 'page_parameter',
      getDataChunk: (applicationContext, [name]) =>
        applicationContext.pageParameters[name],
      getPathTitle: (applicationContext, parts) =>
        parts.length === 1 ? 'Parameter' : parts.at(-1),
      getEditorValueSource: () => 'From the page address',
    }
    const wrapper = await mountForm(
      {
        query: 'select * from customers where city = :value_1',
        parameters: [{ key: 'value_1', value: pageParameter }],
      },
      null,
      {
        dataSourceTest: { isLoading: false, test: vi.fn() },
        formulaData: createFormulaData(
          {
            $registry: {
              exists: () => true,
              get: (registry, name) =>
                registry === 'builderDataProvider'
                  ? pageParameterProvider
                  : useNuxtApp().$registry.get(registry, name),
            },
          },
          ['page_parameter'],
          () => ({ pageParameters: { city: 'London' } })
        ),
      }
    )
    await flushPromises()

    await clickTest(wrapper)

    expect(wrapper.findComponent(TestValuesStub).props('rows')).toMatchObject([
      {
        key: 'value_1',
        label: 'Parameter › city',
        text: 'London',
        empty: false,
        hint: 'From the page address',
      },
    ])
  })

  test('Run test sends the values typed in, and keeps them', async () => {
    const { wrapper, dataSourceTest } = await mountWithTest(pageParameter)
    await clickTest(wrapper)

    wrapper.findComponent(TestValuesStub).vm.$emit('run', { value_1: 'London' })
    await flushPromises()

    expect(hideTestValues).toHaveBeenCalled()
    expect(dataSourceTest.test).toHaveBeenLastCalledWith({
      testValues: { value_1: 'London' },
    })

    // The values are asked again, starting from the one typed in.
    showTestValues.mockClear()
    await clickTest(wrapper)
    expect(showTestValues).toHaveBeenCalledTimes(1)
    expect(wrapper.findComponent(TestValuesStub).props('typed')).toEqual({
      value_1: 'London',
    })
  })

  test('a cleared value is tested as empty', async () => {
    const { wrapper, dataSourceTest } = await mountWithTest({
      formula: "'London'",
      mode: 'simple',
    })
    await clickTest(wrapper)

    wrapper.findComponent(TestValuesStub).vm.$emit('run', { value_1: '' })
    await flushPromises()

    expect(dataSourceTest.test).toHaveBeenLastCalledWith({
      testValues: { value_1: '' },
    })
  })

  test('a list is shown and sent as JSON', async () => {
    const { wrapper, dataSourceTest } = await mountWithTest(
      { formula: "split('a,b', ',')", mode: 'simple' },
      'select * from customers where city = any(:value_1)'
    )
    wrapper.vm.resolveValue = () => ['a', 'b']
    await clickTest(wrapper)

    expect(wrapper.findComponent(TestValuesStub).props('rows')).toMatchObject([
      { key: 'value_1', text: '["a","b"]', json: 'list' },
    ])

    wrapper
      .findComponent(TestValuesStub)
      .vm.$emit('run', { value_1: '["London", "Paris"]' })
    await flushPromises()

    expect(dataSourceTest.test).toHaveBeenLastCalledWith({
      testValues: { value_1: ['London', 'Paris'] },
    })
  })

  test('with empty values sends none', async () => {
    const { wrapper, dataSourceTest } = await mountWithTest(pageParameter)
    await clickTest(wrapper)

    wrapper.findComponent(TestValuesStub).vm.$emit('run-empty')
    await flushPromises()

    expect(hideTestValues).toHaveBeenCalled()
    expect(dataSourceTest.test).toHaveBeenCalledWith()
  })
})

test('formatSQL keeps named parameters', async () => {
  expect(await formatSQL('select :a::int')).toBe('SELECT\n  :a::int')
})

describe('PostgreSQLQueryServiceType', () => {
  const make = () =>
    new PostgreSQLQueryServiceType({
      app: {
        $i18n: { t: (key) => key },
        $registry: { get: () => ({ getType: () => 'postgresql' }) },
      },
    })

  test('is a data source of the PostgreSQL integration', () => {
    const serviceType = make()

    expect(PostgreSQLQueryServiceType.getType()).toBe('postgresql_query')
    expect(serviceType.isDataSource).toBe(true)
    expect(serviceType.integrationType.getType()).toBe('postgresql')
    expect(serviceType.returnsList({ returns_list: true })).toBe(true)
    expect(serviceType.returnsList({})).toBe(false)
  })

  test('the errors of a data source', () => {
    const serviceType = make()

    expect(
      serviceType.getErrorMessage({
        service: { integration_id: null, query: 'select 1' },
      })
    ).toBe('serviceType.errorNoIntegrationSelected')
    expect(
      serviceType.getErrorMessage({
        service: { integration_id: 1, query: ' ' },
      })
    ).toBe('serviceType.errorPostgreSQLQueryMissing')
    expect(
      serviceType.getErrorMessage({
        service: { integration_id: 1, query: 'x', columns_error: 'Nope' },
      })
    ).toBe('Nope')
  })

  test('rows are identified by their id, else their position', () => {
    const serviceType = make()
    const withId = {
      returns_list: true,
      schema: { items: { properties: { id: {}, name: {} } } },
    }
    const withoutId = {
      returns_list: true,
      schema: { items: { properties: { name: {}, _id: {} } } },
    }

    expect(serviceType.getIdProperty(withId, { id: 1 })).toBe('id')
    expect(serviceType.getIdProperty(withoutId, { _id: 0 })).toBe('_id')
    // Columns not found yet: the backend gives the rows their position too.
    expect(
      serviceType.getIdProperty({ returns_list: true, schema: null }, { id: 7 })
    ).toBe('_id')
    expect(
      serviceType
        .getDefaultCollectionFields({
          returns_list: true,
          schema: {
            items: {
              properties: {
                name: { type: 'string' },
                active: { type: 'boolean' },
                tags: { type: 'array' },
                _id: { type: 'integer' },
              },
            },
          },
        })
        .map(({ name, type }) => [name, type])
    ).toEqual([
      ['name', 'text'],
      ['active', 'boolean'],
    ])
  })
})

describe('PostgreSQLQueryServiceType description', () => {
  const describeQuery = (query, parameters) =>
    useNuxtApp()
      .$registry.get('service', 'postgresql_query')
      .getDescription({ query, parameters })

  test('shows each value as the text of its formula', () => {
    expect(
      describeQuery(
        'SELECT name\n  FROM customers WHERE city = :value_1 AND x::text = :other',
        [
          {
            key: 'value_1',
            value: { formula: "get('page_parameter.city')", mode: 'simple' },
          },
        ]
      )
    ).toBe(
      'SELECT name FROM customers WHERE city = {page_parameter.city} AND x::text = :other'
    )
  })

  test('shows an empty value as nothing and an empty query as the name', () => {
    expect(
      describeQuery('SELECT :value_1', [{ key: 'value_1', value: null }])
    ).toBe('SELECT')
    expect(describeQuery('', [])).toBe('serviceType.postgresqlQuery')
  })
})

describe('PostgreSQLQueryServiceForm generated queries', () => {
  test('applies a generated query, and puts the previous one back', async () => {
    const previous = {
      query: 'SELECT * FROM orders WHERE id = :id',
      returns_list: false,
      parameters: [
        { key: 'id', value: { formula: "get('page_parameter.id')" }, id: 1 },
      ],
    }
    const wrapper = await mountForm(previous)

    wrapper.vm.applyGenerated({
      query: 'SELECT id FROM orders WHERE customer_id = :customer ORDER BY id',
      parameters: [
        { name: 'customer', formula: "get('page_parameter.id')" },
        { name: 'since', formula: "concat('2024-', get('page_parameter.m'))" },
      ],
      returns_list: true,
    })

    expect(wrapper.vm.values.query).toBe(
      'SELECT id FROM orders WHERE customer_id = :customer ORDER BY id'
    )
    expect(wrapper.vm.values.returns_list).toBe(true)
    expect(
      wrapper.vm.values.parameters.map(({ key, value }) => [key, value])
    ).toEqual([
      ['customer', { formula: "get('page_parameter.id')", mode: 'simple' }],
      [
        'since',
        {
          formula: "concat('2024-', get('page_parameter.m'))",
          mode: 'advanced',
        },
      ],
    ])

    wrapper.vm.undoGenerated()

    expect(wrapper.vm.values.query).toBe(previous.query)
    expect(wrapper.vm.values.returns_list).toBe(false)
    expect(wrapper.vm.values.parameters).toEqual(previous.parameters)
  })

  test('shows the components of the plugins beside the label', async () => {
    const LabelComponent = defineComponent({
      inject: ['postgresqlQueryForm'],
      template:
        '<span class="label-component">{{ postgresqlQueryForm.query.value }}</span>',
    })
    const getAll = vi.fn(() => ({
      kuma: { getPostgreSQLQueryFormComponents: () => [LabelComponent] },
    }))
    const wrapper = await mountSuspended(PostgreSQLQueryServiceForm, {
      props: { defaultValues: { query: 'SELECT 1' }, service: null },
      global: {
        stubs: {
          FormGroup: FormGroupStub,
          PostgreSQLQueryEditor: QueryEditorStub,
          PostgreSQLQueryTestValues: TestValuesStub,
        },
        mocks: { $t: (key) => key, $registry: { getAll } },
      },
    })

    expect(getAll).toHaveBeenCalledWith('plugin')
    expect(wrapper.find('.label-component').text()).toBe('SELECT 1')
  })

  test('folds the query to one line, until it is clicked', async () => {
    let queryForm
    const LabelComponent = defineComponent({
      setup() {
        queryForm = inject('postgresqlQueryForm')
        return () => null
      },
    })
    const wrapper = await mountSuspended(PostgreSQLQueryServiceForm, {
      props: {
        defaultValues: { query: 'SELECT id\nFROM orders\nORDER BY id' },
        service: null,
      },
      global: {
        stubs: {
          FormGroup: FormGroupStub,
          PostgreSQLQueryEditor: QueryEditorStub,
          PostgreSQLQueryTestValues: TestValuesStub,
        },
        mocks: {
          $t: (key, count) =>
            typeof count === 'number' ? `${key}:${count}` : key,
          $registry: {
            getAll: () => ({
              kuma: {
                getPostgreSQLQueryFormComponents: () => [LabelComponent],
              },
            }),
          },
        },
      },
    })
    const folded = () => wrapper.find('.postgresql-query-form__folded')
    expect(folded().exists()).toBe(false)

    queryForm.fold('Replaced when you write SQL')
    await flushPromises()
    expect(folded().text()).toContain('SELECT id')
    expect(folded().text()).not.toContain('FROM orders')
    expect(folded().text()).toContain('postgresqlQueryServiceForm.lines:3')
    expect(folded().text()).toContain('Replaced when you write SQL')

    await folded().trigger('click')
    expect(folded().exists()).toBe(false)

    queryForm.fold('Replaced when you write SQL')
    await flushPromises()
    queryForm.fold('')
    await flushPromises()
    expect(folded().exists()).toBe(false)
  })
})
