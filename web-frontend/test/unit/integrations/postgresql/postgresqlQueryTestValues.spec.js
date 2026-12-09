import { TestApp } from '@baserow/test/helpers/testApp'
import PostgreSQLQueryTestValues from '@baserow/modules/integrations/postgresql/components/services/PostgreSQLQueryTestValues'

describe('PostgreSQLQueryTestValues', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const mount = (rows) =>
    testApp.mount(PostgreSQLQueryTestValues, { props: { rows } })

  test('a list must be typed in as a JSON list', async () => {
    const wrapper = await mount([
      { key: 'ids', label: 'Ids', text: '[1,2]', empty: false, json: 'list' },
    ])
    wrapper.vm.inputs = { ids: '1, 2' }

    wrapper.vm.run()
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('run')).toBeUndefined()
    expect(wrapper.vm.errors).toEqual({
      ids: 'postgresqlQueryTestValues.invalidList',
    })

    wrapper.vm.inputs = { ids: '[1, 2, 3]' }
    wrapper.vm.run()

    expect(wrapper.emitted('run')).toEqual([[{ ids: '[1, 2, 3]' }]])
  })

  test('an object must be typed in as a JSON object', async () => {
    const wrapper = await mount([
      { key: 'meta', label: 'Meta', text: '{}', empty: false, json: 'object' },
      { key: 'name', label: 'Name', text: 'Ada', empty: false, json: null },
    ])
    wrapper.vm.inputs = { meta: '[1]', name: 'not json' }

    wrapper.vm.run()

    expect(wrapper.emitted('run')).toBeUndefined()
    expect(Object.keys(wrapper.vm.errors)).toEqual(['meta'])
  })
})
