import { mountSuspended } from '@nuxt/test-utils/runtime'

import TwoWaySyncDeactivatedNotification from '@baserow_enterprise/components/notifications/TwoWaySyncDeactivatedNotification'

describe('TwoWaySyncDeactivatedNotification', () => {
  test.each([
    [
      'LICENSE_UNAVAILABLE',
      "Shop two-way sync was turned off because the workspace's license",
    ],
    [undefined, 'Shop two-way sync deactivated because an update failed'],
  ])('reason %s', async (reason, expected) => {
    const wrapper = await mountSuspended(TwoWaySyncDeactivatedNotification, {
      props: {
        workspace: { id: 1 },
        notification: {
          type: 'two_way_sync_deactivated',
          read: true,
          data: {
            table_name: 'Shop',
            table_id: 2,
            database_id: 3,
            deactivation_reason: reason,
          },
        },
      },
    })

    expect(wrapper.text()).toContain(expected)
  })
})
