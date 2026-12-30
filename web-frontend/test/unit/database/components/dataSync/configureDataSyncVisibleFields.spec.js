import { flushPromises } from '@vue/test-utils'
import { vi } from 'vitest'
import { reactive } from 'vue'

import { TestApp } from '@baserow/test/helpers/testApp'
import ConfigureDataSyncVisibleFields from '@baserow/modules/database/components/dataSync/ConfigureDataSyncVisibleFields'
import { TwoWaySyncStrategyType } from '@baserow/modules/database/twoWaySyncStrategyTypes'

describe('ConfigureDataSyncVisibleFields', () => {
  let testApp = null
  let mockServer = null

  beforeEach(() => {
    testApp = new TestApp()
    mockServer = testApp.mockServer
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  const database = { id: 10, workspace: { id: 1 } }
  const property = (key, name) => ({
    key,
    name,
    field_type: 'text',
    unique_primary: key === 'id',
    initially_selected: true,
  })

  async function mountForPostgreSQL() {
    const dataSync = {
      id: 42,
      type: 'postgresql',
      synced_properties: [{ key: 'id' }, { key: 'name' }],
      auto_add_new_properties: false,
      delete_unmatched_rows: true,
      two_way_sync: false,
    }
    const table = reactive({ id: 20, name: 'Synced', data_sync: dataSync })
    mockServer.mock
      .onGet('/database/data-sync/42/properties/')
      .reply(200, [
        property('id', 'Row ID'),
        property('name', 'Name'),
        property('extra', 'Extra'),
      ])
    const wrapper = await testApp.mount(ConfigureDataSyncVisibleFields, {
      propsData: { database, table },
    })
    await flushPromises()
    return wrapper
  }

  const switchFor = (wrapper, text) =>
    wrapper.findAll('.switch').find((s) => s.text().includes(text))

  test('the group heading does not replace the individual property names', async () => {
    const wrapper = await mountForPostgreSQL()
    for (const name of ['Name', 'Extra']) {
      const toggle = switchFor(wrapper, name)
      expect(toggle.attributes('aria-labelledby')).toBeUndefined()
      expect(toggle.text()).toBe(name)
    }
  })

  test('asks for the password only for columns that are not saved yet', async () => {
    const sent = []
    mockServer.mock.onPatch('/database/data-sync/42/').reply((config) => {
      const body = JSON.parse(config.data)
      sent.push(body)
      if (sent.length === 1) {
        return [400, { error: 'ERROR_SYNC_ERROR', detail: 'wrong password' }]
      }
      return [
        200,
        {
          id: 42,
          type: 'postgresql',
          synced_properties: body.synced_properties.map((key) => ({ key })),
          auto_add_new_properties: false,
          delete_unmatched_rows: true,
          two_way_sync: false,
        },
      ]
    })
    const wrapper = await mountForPostgreSQL()
    const password = () => wrapper.find('input[type="password"]')
    const saveButton = () =>
      wrapper.findAll('button').find((b) => b.text().includes('action.save'))
    const save = async () => {
      await saveButton().trigger('click')
      await flushPromises()
    }
    await wrapper
      .findAll('.checkbox')
      .find((c) => c.text().includes('syncTable'))
      .trigger('click')

    await switchFor(wrapper, 'Name').trigger('click')
    expect(password().exists()).toBe(false)
    await switchFor(wrapper, 'Name').trigger('click')
    await switchFor(wrapper, 'Extra').trigger('click')
    await password().setValue('wrong')
    await save()

    expect(sent[0].synced_properties).toEqual(['id', 'name', 'extra'])
    expect(sent[0].postgresql_password).toBe('wrong')
    expect(saveButton()).toBeDefined()
    expect(wrapper.text()).toContain('wrong password')

    await password().setValue('secret')
    await save()
    expect(sent[1].postgresql_password).toBe('secret')
    expect(password().exists()).toBe(false)
    expect(wrapper.text()).not.toContain('wrong password')

    await switchFor(wrapper, 'Name').trigger('click')
    await save()
    await switchFor(wrapper, 'Name').trigger('click')
    expect(password().exists()).toBe(true)
  })

  test('asks for the password when two-way sync is switched on', async () => {
    class FakeTwoWaySyncStrategyType extends TwoWaySyncStrategyType {
      static getType() {
        return 'fake_two_way'
      }

      getDescription() {
        return ''
      }
    }
    const registry = testApp.getRegistry()
    registry.register(
      'twoWaySyncStrategy',
      new FakeTwoWaySyncStrategyType({ app: testApp._app })
    )
    vi.spyOn(
      registry.get('dataSync', 'postgresql'),
      'getTwoWayDataSyncStrategy'
    ).mockReturnValue('fake_two_way')
    let sent = null
    mockServer.mock.onPatch('/database/data-sync/42/').reply((config) => {
      sent = JSON.parse(config.data)
      return [
        200,
        {
          id: 42,
          type: 'postgresql',
          synced_properties: sent.synced_properties.map((key) => ({ key })),
          auto_add_new_properties: false,
          delete_unmatched_rows: true,
          two_way_sync: true,
        },
      ]
    })
    const wrapper = await mountForPostgreSQL()
    const password = () => wrapper.find('input[type="password"]')
    await wrapper
      .findAll('.checkbox')
      .find((c) => c.text().includes('syncTable'))
      .trigger('click')
    expect(password().exists()).toBe(false)

    await switchFor(wrapper, 'createDataSync.twoWaySyncLabel').trigger('click')
    await password().setValue('secret')
    await wrapper
      .findAll('button')
      .find((b) => b.text().includes('action.save'))
      .trigger('click')
    await flushPromises()

    expect(sent).toMatchObject({
      two_way_sync: true,
      postgresql_password: 'secret',
    })
  })
})
