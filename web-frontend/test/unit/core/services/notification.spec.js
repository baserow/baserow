import { expect, test, vi } from 'vitest'

import NotificationService from '@baserow/modules/core/services/notification'

test('encodes the ids when marking a notification as read', () => {
  const client = { patch: vi.fn() }

  NotificationService(client).markAsRead('a/1', 'a/b?c=')

  expect(client.patch).toHaveBeenCalledWith(
    '/notifications/a%2F1/a%2Fb%3Fc%3D/',
    { read: true }
  )
})
