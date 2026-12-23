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

  test.each(['--max-old-space-size=4096', '--max_old_space_size=4096'])(
    'keep the heap limit %s the developer set themselves',
    (option) => {
      const env = {
        BASEROW_FRONTEND_LOW_MEMORY: 'true',
        NODE_OPTIONS: option,
      }

      expect(devNodeOptions(env)).toBe(option)
    }
  )
})
