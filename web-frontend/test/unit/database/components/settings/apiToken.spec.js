import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import APIToken from '@baserow/modules/database/components/settings/APIToken'
import Copied from '@baserow/modules/core/components/Copied'
import { copyToClipboard } from '@baserow/modules/core/utils/clipboard'

vi.mock('@baserow/modules/core/utils/clipboard', () => ({
  copyToClipboard: vi.fn(),
}))

describe('APIToken', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    copyToClipboard.mockClear()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    testApp.afterEach()
  })

  async function copyToken(options = {}) {
    const { workspace } = await testApp.mockServer.createAppAndWorkspace({
      id: 1,
      name: 'Table',
    })
    const token = { id: 1, key: 'secret-key', workspace: workspace.id }
    const wrapper = await testApp.mount(APIToken, {
      props: { token: { ...token, name: 'Token', permissions: {} } },
      ...options,
    })
    await wrapper.find('.api-token__more').trigger('click')
    await wrapper
      .findComponent({ name: 'Context' })
      .find('.api-token__key-copy')
      .trigger('click')
    return wrapper
  }

  test.each([
    { outcome: 'copied', refusal: null, shown: 1, toasts: [] },
    {
      outcome: 'refused by the browser',
      refusal: new DOMException('denied', 'NotAllowedError'),
      shown: 0,
      toasts: [{ type: 'error', title: 'apiToken.copyFailedTitle' }],
    },
  ])('copies the token: $outcome', async ({ refusal, shown, toasts }) => {
    if (refusal) copyToClipboard.mockRejectedValueOnce(refusal)
    vi.spyOn(Copied.methods, 'show')

    await copyToken()
    await flushPromises()

    expect(copyToClipboard).toHaveBeenCalledExactlyOnceWith('secret-key')
    expect(Copied.methods.show).toHaveBeenCalledTimes(shown)
    expect(testApp.store.state.toast.items).toMatchObject(toasts)
  })

  test('a copy that finishes after the token is closed raises no error', async () => {
    let finishCopy
    copyToClipboard.mockReturnValueOnce(
      new Promise((resolve) => (finishCopy = resolve))
    )
    const errorHandler = vi.fn()

    const wrapper = await copyToken({ global: { config: { errorHandler } } })
    wrapper.unmount()
    finishCopy()
    await flushPromises()

    expect(errorHandler).not.toHaveBeenCalled()
  })
})
