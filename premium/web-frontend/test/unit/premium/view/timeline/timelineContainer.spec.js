import TimelineContainer from '@baserow_premium/components/views/timeline/TimelineContainer.vue'
import { PremiumTestApp } from '@baserow_premium_test/helpers/premiumTestApp'

test('the floating + is named "Add row"', async () => {
  const testApp = new PremiumTestApp()
  const wrapper = await testApp.mount(TimelineContainer, {
    props: {
      database: { id: 1, workspace: { id: 1 } },
      table: { id: 1 },
      view: { id: 1, timescale: 'month', filters: [], decorations: [] },
      fields: [],
      readOnly: false,
      storePrefix: 'page/',
    },
    global: { stubs: { RowCreateModal: true, RowEditModal: true } },
  })

  expect(wrapper.get('.button-floating').attributes('aria-label')).toBe(
    'gridView.addRow'
  )
  await testApp.afterEach()
})
