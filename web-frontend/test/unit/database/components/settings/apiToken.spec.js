import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import APIToken from '@baserow/modules/database/components/settings/APIToken'
import APITokenSettings from '@baserow/modules/database/components/settings/APITokenSettings'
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

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  test('the three permission examples are readable without adding controls', async () => {
    testApp.mock.onGet('/database/tokens/').reply(200, [{ id: 1 }])
    const wrapper = await testApp.mount(APITokenSettings, {
      global: { stubs: { APIToken: true } },
    })

    const legend = wrapper.get('.api-token__legend')
    expect(legend.text()).toContain('apiTokenSettings.hasFullPermissions')
    expect(legend.text()).toContain(
      'apiTokenSettings.hasOnlySelectedPermissions'
    )
    expect(legend.text()).toContain('apiTokenSettings.noPermissions')
    expect(
      legend
        .find('button, [role="switch"], [role="checkbox"], [tabindex]')
        .exists()
    ).toBe(false)
  })

  test('names each operation in its token and database and updates a partial permission once', async () => {
    const table = { id: 3, name: 'Orders' }
    const { workspace, application } =
      await testApp.mockServer.createAppAndWorkspace(table)
    const token = {
      id: 7,
      name: 'Reporting',
      workspace: workspace.id,
      permissions: {
        create: false,
        read: [['table', table.id]],
        update: true,
        delete: false,
      },
    }
    testApp.mock.onPatch('/database/tokens/7/').reply(200, {})
    testApp.mock.onGet('/database/tokens/').reply(200, [token])
    const wrapper = await testApp.mount(APITokenSettings)
    const expand = wrapper.get('button.api-token__expand')
    expect(expand.attributes('aria-expanded')).toBe('false')
    await expand.trigger('click')
    await flushPromises()
    expect(expand.attributes('aria-expanded')).toBe('true')

    const names = (selector) =>
      wrapper.findAll(selector).map((button) =>
        button
          .attributes('aria-labelledby')
          .split(' ')
          .map((id) => wrapper.get('#' + id).text())
      )
    const operations = [
      'apiToken.create',
      'apiToken.read',
      'apiToken.update',
      'apiToken.delete',
    ]
    expect(names('.api-token__expand')).toEqual([
      ['apiToken.showDatabases', token.name],
    ])
    expect(names('.api-token__head .switch')).toEqual(
      operations.map((op) => [op, token.name, workspace.name])
    )
    expect(names('.api-token__body .switch')).toEqual(
      operations.map((op) => [
        op,
        token.name,
        `${application.name} ${application.id}`,
      ])
    )

    const partial = wrapper.get('.api-token__body button[role="checkbox"]')
    expect(partial.attributes('aria-checked')).toBe('mixed')
    await partial.trigger('click')
    await flushPromises()
    expect(testApp.mock.history.patch).toHaveLength(1)
    expect(
      JSON.parse(testApp.mock.history.patch[0].data).permissions.read
    ).toEqual([])
    expect(partial.attributes('aria-checked')).toBe('false')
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
