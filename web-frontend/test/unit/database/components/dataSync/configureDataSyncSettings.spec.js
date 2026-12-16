import { flushPromises } from '@vue/test-utils'
import { reactive } from 'vue'

import { TestApp } from '@baserow/test/helpers/testApp'
import ConfigureDataSyncSettings from '@baserow/modules/database/components/dataSync/ConfigureDataSyncSettings'

describe('ConfigureDataSyncSettings', () => {
  let testApp = null
  let mockServer = null

  beforeEach(() => {
    testApp = new TestApp()
    mockServer = testApp.mockServer
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('keeps the form open when the API refuses the save', async () => {
    const dataSync = {
      id: 42,
      type: 'postgresql',
      synced_properties: [{ key: 'id' }, { key: 'name' }],
      auto_add_new_properties: false,
      delete_unmatched_rows: true,
      two_way_sync: false,
      postgresql_host: 'db.example.com',
      postgresql_username: 'reader',
      postgresql_port: 5432,
      postgresql_database: 'hr',
      postgresql_schema: 'public',
      postgresql_table: 'src_table',
      postgresql_sslmode: 'prefer',
    }
    const detail =
      'When changing the connection target, the credential must be re-supplied.'
    mockServer.mock.onGet('/database/data-sync/42/').reply(200, dataSync)
    mockServer.mock
      .onPatch('/database/data-sync/42/')
      .reply(400, { error: 'ERROR_DATA_SYNC_CREDENTIAL_REQUIRED', detail })
    const wrapper = await testApp.mount(ConfigureDataSyncSettings, {
      propsData: {
        database: { id: 10, workspace: { id: 1 } },
        table: reactive({ id: 20, name: 'Synced', data_sync: dataSync }),
      },
    })
    await flushPromises()
    const button = (text) =>
      wrapper.findAll('button, a').find((b) => b.text().includes(text))

    await wrapper
      .findAll('input')
      .find((i) => i.element.value === 'src_table')
      .setValue('other_table')
    await wrapper
      .findAll('.checkbox')
      .find((c) => c.text().includes('syncTable'))
      .trigger('click')
    await button('action.save').trigger('click')
    await flushPromises()

    expect(button('action.save')).toBeDefined()
    expect(button('action.hide')).toBeUndefined()
    expect(wrapper.text()).toContain(detail)
  })
})
