// @vitest-environment node
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { describe, expect, test } from 'vitest'

const preload = fileURLToPath(
  new URL('../../../config/devAllocator.mjs', import.meta.url)
)

const purgeDelay = (env) =>
  execFileSync(
    process.execPath,
    ['--import', preload, '-p', 'process.env.MIMALLOC_PURGE_DELAY'],
    { env, encoding: 'utf8' }
  ).trim()

describe('Native allocator settings of the dev server', () => {
  test('are left untouched when low memory mode is off', () => {
    expect(purgeDelay({})).toBe('undefined')
    expect(purgeDelay({ BASEROW_FRONTEND_LOW_MEMORY: 'false' })).toBe(
      'undefined'
    )
  })

  test('return freed memory at once in low memory mode', () => {
    expect(purgeDelay({ BASEROW_FRONTEND_LOW_MEMORY: 'true' })).toBe('0')
  })

  test('keep a purge delay the developer set themselves', () => {
    const env = {
      BASEROW_FRONTEND_LOW_MEMORY: 'true',
      MIMALLOC_PURGE_DELAY: '50',
    }

    expect(purgeDelay(env)).toBe('50')
  })
})
