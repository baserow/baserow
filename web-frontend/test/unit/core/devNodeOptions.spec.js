// @vitest-environment node
import { describe, expect, test } from 'vitest'

import { devNodeOptions } from '../../../config/devNodeOptions.mjs'

describe('Node options of the dev server', () => {
  test('are left untouched when low memory mode is off', () => {
    expect(devNodeOptions({})).toBe('')
    expect(devNodeOptions({ NODE_OPTIONS: '--inspect' })).toBe('--inspect')
    expect(devNodeOptions({ BASEROW_FRONTEND_LOW_MEMORY: 'false' })).toBe('')
  })

  test('cap the heap in low memory mode', () => {
    const env = {
      BASEROW_FRONTEND_LOW_MEMORY: 'true',
      NODE_OPTIONS: '--inspect',
    }

    expect(devNodeOptions(env)).toMatch(/^--inspect --max-old-space-size=\d+$/)
  })

  test('keep a heap limit the developer set themselves', () => {
    const env = {
      BASEROW_FRONTEND_LOW_MEMORY: 'true',
      NODE_OPTIONS: '--max-old-space-size=4096',
    }

    expect(devNodeOptions(env)).toBe('--max-old-space-size=4096')
  })
})
