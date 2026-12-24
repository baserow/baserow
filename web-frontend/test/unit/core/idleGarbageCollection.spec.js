// @vitest-environment node
import { performance } from 'node:perf_hooks'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { collectGarbageWhenIdle } from '../../../config/idleGarbageCollection'

const started = Symbol.for('baserow.idleGarbageCollection')
const CHECK_INTERVAL_MS = 30_000
const BUSY = 0.5
const IDLE = 0.01

describe('idle garbage collection of the dev server', () => {
  let utilization
  let collect

  const passInterval = (value) => {
    utilization = value
    vi.advanceTimersByTime(CHECK_INTERVAL_MS)
  }

  beforeEach(() => {
    vi.useFakeTimers()
    utilization = IDLE
    vi.spyOn(performance, 'eventLoopUtilization').mockImplementation(() => ({
      utilization,
    }))
    collect = vi.fn()
    delete globalThis[started]
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    delete globalThis[started]
  })

  test('collects once after the server stops being busy', () => {
    collectGarbageWhenIdle(collect)

    passInterval(BUSY)
    passInterval(BUSY)
    expect(collect).not.toHaveBeenCalled()

    passInterval(IDLE)
    passInterval(IDLE)
    expect(collect).toHaveBeenCalledTimes(1)
  })

  test('does not collect on a server that was never busy', () => {
    collectGarbageWhenIdle(collect)

    passInterval(IDLE)
    passInterval(IDLE)

    expect(collect).not.toHaveBeenCalled()
  })

  test('starts a single check when called again after a Nuxt restart', () => {
    collectGarbageWhenIdle(collect)
    collectGarbageWhenIdle(collect)

    passInterval(BUSY)
    passInterval(IDLE)

    expect(collect).toHaveBeenCalledTimes(1)
  })

  test('collects for real with the collector it exposes itself', async () => {
    vi.useRealTimers()
    const held = new WeakRef({})
    await new Promise((resolve) => setImmediate(resolve))
    let exposed
    vi.spyOn(globalThis, 'setInterval').mockImplementation((check) => {
      exposed = check
      return { unref: vi.fn() }
    })

    collectGarbageWhenIdle()
    utilization = BUSY
    exposed()
    utilization = IDLE
    exposed()

    expect(held.deref()).toBeUndefined()
  })
})
