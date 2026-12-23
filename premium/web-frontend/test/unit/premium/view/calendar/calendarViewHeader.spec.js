import { PremiumTestApp } from '@baserow_premium_test/helpers/premiumTestApp'
import CalendarViewHeader from '@baserow_premium/components/views/calendar/CalendarViewHeader.vue'

describe('Calendar toolbar', () => {
  let testApp

  beforeEach(() => {
    testApp = new PremiumTestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('the date field action is disabled on a read-only calendar but search is available', async () => {
    const dateField = { id: 2, name: 'Due date', type: 'date' }
    testApp.store.commit('page/view/calendar/SET_DATE_FIELD_ID', dateField.id)
    const wrapper = await testApp.mount(CalendarViewHeader, {
      props: {
        view: { date_field: dateField.id, _: { loading: false } },
        table: {},
        fields: [dateField],
        database: { workspace: { id: 1 } },
        readOnly: true,
        storePrefix: 'page/',
      },
      global: {
        stubs: { SelectDateFieldModal: true, ViewFieldsContext: true },
      },
    })
    const [date, labels, search] = wrapper.findAll('button.header__filter-link')
    expect(date.element.disabled).toBe(true)
    expect(labels.attributes('type')).toBe('button')
    expect(search.attributes('aria-label')).toBe('action.search')
    expect(search.element.disabled).toBe(false)
  })
})
