import { TestApp } from '@baserow/test/helpers/testApp'
import FieldDateSubForm from '@baserow/modules/database/components/field/FieldDateSubForm'

describe('FieldDateSubForm', () => {
  let testApp = null

  beforeAll(() => {
    testApp = new TestApp()
  })

  afterEach(() => {
    testApp.afterEach()
  })

  test.each([
    ['*', '*', 'ISO', '24'],
    ['US', null, 'US', '24'],
  ])(
    'a stored %s / %s format is submitted as %s / %s',
    async (dateFormat, timeFormat, expectedDate, expectedTime) => {
      const wrapper = await testApp.mount(FieldDateSubForm, {
        propsData: {
          table: { id: 1 },
          view: { id: 1 },
          primary: false,
          allFieldsInTable: [],
          database: { id: 1, workspace: { id: 1 } },
          defaultValues: {
            name: 'Due',
            date_format: dateFormat,
            date_include_time: false,
            date_time_format: timeFormat,
            date_show_tzinfo: false,
            date_force_timezone: null,
          },
        },
      })

      expect(wrapper.vm.getFormValues()).toMatchObject({
        date_format: expectedDate,
        date_time_format: expectedTime,
      })
    }
  )
})
