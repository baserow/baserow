import { describe, expect, test, vi } from 'vitest'

import { captureEvent } from '@baserow/modules/core/utils/analytics'

describe('captureEvent', () => {
  test('sends the event with its properties', () => {
    const posthog = { capture: vi.fn() }

    captureEvent(posthog, 'builder_client_action', { page_id: 1 })

    expect(posthog.capture).toHaveBeenCalledWith('builder_client_action', {
      page_id: 1,
    })
  })

  test('sends nothing without PostHog, like on a published site', () => {
    expect(() => captureEvent(undefined, 'builder_client_action')).not.toThrow()
  })

  test('never throws when PostHog fails', () => {
    const posthog = {
      capture: vi.fn(() => {
        throw new Error('blocked')
      }),
    }

    expect(() => captureEvent(posthog, 'builder_client_action')).not.toThrow()
  })
})
