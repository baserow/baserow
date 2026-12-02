import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import CreateTableModal from '@baserow/modules/database/components/table/CreateTableModal'
import CreateDataSync from '@baserow/modules/database/components/table/CreateDataSync'

describe('CreateTableModal', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('switches from a data sync back to a new table', async () => {
    const wrapper = await testApp.mount(CreateTableModal, {
      propsData: { database: { id: 1, workspace: { id: 1 }, tables: [] } },
    })
    await wrapper.vm.show()
    await flushPromises()

    wrapper.vm.setChosenType('ical_calendar')
    await flushPromises()

    // The data sync form is still the rendered one when the type changes.
    expect(() => wrapper.vm.setChosenType('')).not.toThrow()
    await flushPromises()
    expect(wrapper.vm.isImporter).toBe(true)
  })

  test('switching data sync type turns the sync options back to defaults', async () => {
    const wrapper = await testApp.mount(CreateDataSync, {
      propsData: {
        database: { id: 1, workspace: { id: 1 }, tables: [] },
        chosenType: 'postgresql',
      },
      // The type specific forms aren't needed for the sync options.
      global: { stubs: { TableForm: true } },
    })
    wrapper.vm.twoWaySync = true
    wrapper.vm.autoAddNewProperties = true
    wrapper.vm.deleteUnmatchedRows = false

    // iCal doesn't support two-way sync, so a leftover `true` is rejected by
    // the backend.
    await wrapper.setProps({ chosenType: 'ical_calendar' })

    const { twoWaySync, autoAddNewProperties, deleteUnmatchedRows } = wrapper.vm
    expect({ twoWaySync, autoAddNewProperties, deleteUnmatchedRows }).toEqual({
      twoWaySync: false,
      autoAddNewProperties: false,
      deleteUnmatchedRows: true,
    })
  })
})
