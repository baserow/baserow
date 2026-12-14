import { afterEach, describe, expect, test, vi } from 'vitest'
import { copyToClipboard } from '@baserow/modules/core/utils/clipboard'

describe('copyToClipboard', () => {
  const denied = new DOMException('Write permission denied.', 'NotAllowedError')
  const clipboardApi = {
    refused: () =>
      vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(denied),
    missing: () =>
      vi.spyOn(navigator, 'clipboard', 'get').mockReturnValue(undefined),
  }
  let copied

  function copyCommand(runs, dispatchesCopy = true) {
    copied = {}
    document.execCommand = vi.fn(() => {
      if (dispatchesCopy) {
        const event = new Event('copy')
        event.clipboardData = { setData: (type, data) => (copied[type] = data) }
        document.dispatchEvent(event)
      }
      return runs
    })
  }

  afterEach(() => {
    delete document.execCommand
    vi.restoreAllMocks()
  })

  test.each(['refused', 'missing'])(
    'with the clipboard API %s, copies with the copy command',
    async (api) => {
      clipboardApi[api]()
      copyCommand(true)

      await copyToClipboard('secret-key')

      expect(copied).toStrictEqual({ 'text/plain': 'secret-key' })
    }
  )

  test('rejects when the copy command is refused too', async () => {
    clipboardApi.refused()
    copyCommand(false)

    await expect(copyToClipboard('secret-key')).rejects.toBe(denied)
  })

  test('rejects when the copy command reports success without copying', async () => {
    clipboardApi.refused()
    copyCommand(true, false)

    await expect(copyToClipboard('secret-key')).rejects.toBe(denied)
  })

  test('throws straight away when the clipboard API is missing and the copy command is refused', () => {
    clipboardApi.missing()
    copyCommand(false)

    expect(() => copyToClipboard('secret-key')).toThrow()
  })
})
