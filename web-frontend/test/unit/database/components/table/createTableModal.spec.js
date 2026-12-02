import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import CreateTableModal from '@baserow/modules/database/components/table/CreateTableModal'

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
})
