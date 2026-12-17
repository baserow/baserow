import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import { TestApp } from '@baserow/test/helpers/testApp'
import { heldBack } from '@baserow/test/helpers/heldBack'
import { providePosthog } from '@baserow/test/helpers/posthog'
import UserTemplatePrivateLinkContext from '@baserow/modules/core/components/template/UserTemplatePrivateLinkContext'

const TOKEN = 'a'.repeat(64)
const NEW_TOKEN = 'b'.repeat(64)

const userTemplate = (values = {}) => ({
  id: 3,
  slug: 'sprint-tracker',
  type: 'user',
  name: 'Sprint Tracker',
  state: 'private',
  private_link_token: null,
  ...values,
})

describe('UserTemplatePrivateLinkContext', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    vi.stubGlobal('navigator', {
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    })
  })

  afterEach(async () => {
    vi.unstubAllGlobals()
    await testApp.afterEach()
  })

  const mountAndOpen = async (template) => {
    const wrapper = await testApp.mount(UserTemplatePrivateLinkContext, {
      props: {
        template,
        onChanged: (changed) => wrapper.setProps({ template: changed }),
      },
    })
    wrapper.vm.toggle(document.body, 'bottom', 'right', 4, 0, true)
    await flushPromises()
    return wrapper
  }

  const urlToken = (wrapper) => {
    const box = wrapper.find('.user-template-private-link__url-box')
    return box.exists() ? new URL(box.text()).pathname.split('/').pop() : null
  }

  const sentRequests = () =>
    [...testApp.mock.history.patch, ...testApp.mock.history.post].map(
      ({ method, url, data }) => [method, url, data && JSON.parse(data)]
    )

  test('creates the link and shows it', async () => {
    const posthog = providePosthog(testApp.nuxtApp)
    testApp.mock
      .onPatch('/templates/sprint-tracker/')
      .reply(200, userTemplate({ private_link_token: TOKEN }))
    const wrapper = await mountAndOpen(userTemplate())

    expect(urlToken(wrapper)).toBeNull()

    await wrapper.find('button').trigger('click')
    await flushPromises()

    expect(sentRequests()).toStrictEqual([
      ['patch', '/templates/sprint-tracker/', { private_link: true }],
    ])
    const url = new URL(
      wrapper.find('.user-template-private-link__url-box').text()
    )
    expect(url.pathname).toBe(`/template/sprint-tracker/private-link/${TOKEN}`)
    expect(testApp.store.state.toast.items[0]).toMatchObject({
      type: 'success',
      title: 'userTemplatePrivateLink.createdTitle',
    })

    await wrapper.find('.user-template-private-link__action').trigger('click')
    await flushPromises()

    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(url.toString())
    expect(posthog.capture.mock.calls).toEqual([
      [
        'template_link_copied',
        expect.objectContaining({
          template_id: 3,
          template_type: 'user',
          source: 'browser',
        }),
      ],
    ])
  })

  const ROTATE_URL = '/templates/sprint-tracker/rotate-private-link-token/'

  test('closes once its template is blocked', async () => {
    const shared = userTemplate({ private_link_token: TOKEN })
    const wrapper = await mountAndOpen(shared)

    await wrapper.setProps({ template: { ...shared, state: 'blocked' } })

    expect(wrapper.vm.isOpen()).toBe(false)
  })

  test('asks before generating a new link', async () => {
    testApp.mock
      .onPost(ROTATE_URL)
      .reply(200, userTemplate({ private_link_token: NEW_TOKEN }))
    const opener = document.body.appendChild(document.createElement('div'))
    const outside = document.body.appendChild(document.createElement('div'))
    const wrapper = await testApp.mount(UserTemplatePrivateLinkContext, {
      props: {
        template: userTemplate({ private_link_token: TOKEN }),
        onChanged: (changed) => wrapper.setProps({ template: changed }),
      },
      global: { stubs: { Teleport: false } },
    })
    wrapper.vm.toggle(opener, 'bottom', 'right', 4, 0, true)
    await flushPromises()
    const find = (selector) => document.body.querySelector(selector)
    const press = async (element) => {
      element.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
      element.click()
      await flushPromises()
      await new Promise((resolve) => setTimeout(resolve))
      await flushPromises()
    }
    const shownToken = () =>
      new URL(find('.user-template-private-link__url-box').textContent).pathname
        .split('/')
        .pop()
    const confirmModal = () => find('.user-template-modal')
    const footerButton = (index) =>
      confirmModal().querySelectorAll('.user-template-modal__footer button')[
        index
      ]
    const regenerateButton = () =>
      find('[aria-label="userTemplatePrivateLink.regenerate"]')
    const askToRegenerate = () => {
      regenerateButton().focus()
      return press(regenerateButton())
    }
    const tab = (shiftKey) =>
      document.activeElement.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Tab', shiftKey, bubbles: true })
      )

    await askToRegenerate()

    expect(confirmModal().textContent).toContain(
      'userTemplatePrivateLink.confirmTitle'
    )
    expect(document.activeElement).toBe(footerButton(0))
    footerButton(1).focus()
    tab(false)
    expect(document.activeElement).toBe(find('.user-template-modal__close'))
    tab(true)
    expect(document.activeElement).toBe(footerButton(1))

    await press(footerButton(0))

    expect(confirmModal()).toBeNull()
    expect(document.activeElement).toBe(regenerateButton())
    expect(sentRequests()).toStrictEqual([])
    expect(shownToken()).toBe(TOKEN)
    expect(wrapper.vm.isOpen()).toBe(true)

    await askToRegenerate()
    await press(footerButton(1))

    expect(sentRequests()).toStrictEqual([['post', ROTATE_URL, undefined]])
    expect(shownToken()).toBe(NEW_TOKEN)
    expect(testApp.store.state.toast.items).toMatchObject([
      { type: 'success', title: 'userTemplatePrivateLink.regeneratedTitle' },
    ])
    expect(confirmModal()).toBeNull()
    expect(wrapper.vm.isOpen()).toBe(true)

    await press(outside)

    expect(wrapper.vm.isOpen()).toBe(false)
  })

  test.each([
    [
      'remove',
      '.context__footer .button-text',
      ['patch', '/templates/sprint-tracker/', { private_link: false }],
      null,
      'removedTitle',
    ],
  ])(
    'sends %s without a confirmation',
    async (operation, selector, request, token, toastTitle) => {
      const answer = [200, userTemplate({ private_link_token: token })]
      testApp.mock.onPatch('/templates/sprint-tracker/').reply(...answer)
      testApp.mock.onPost(ROTATE_URL).reply(...answer)
      const wrapper = await mountAndOpen(
        userTemplate({ private_link_token: TOKEN })
      )

      await wrapper.find(selector).trigger('click')
      await flushPromises()

      expect(sentRequests()).toStrictEqual([request])
      expect(urlToken(wrapper)).toBe(token)
      expect(testApp.store.state.toast.items[0]).toMatchObject({
        type: 'success',
        title: `userTemplatePrivateLink.${toastTitle}`,
      })
      expect(wrapper.vm.isOpen()).toBe(true)
    }
  )

  test('shows an error instead of copied when the link cannot be copied', async () => {
    const posthog = providePosthog(testApp.nuxtApp)
    navigator.clipboard.writeText.mockRejectedValueOnce(new Error('denied'))
    const wrapper = await mountAndOpen(
      userTemplate({ private_link_token: TOKEN })
    )

    await wrapper.find('.user-template-private-link__action').trigger('click')
    await flushPromises()

    expect(testApp.store.state.toast.items[0]).toMatchObject({
      type: 'error',
      title: 'copied.linkFailedTitle',
      message: 'copied.linkFailedMessage',
    })
    expect(wrapper.find('.copied--show').exists()).toBe(false)
    expect(posthog.capture).not.toHaveBeenCalled()
  })

  test('a late answer for a template leaves the one shown since alone', async () => {
    const { reply, send } = heldBack()
    testApp.mock.onPatch('/templates/sprint-tracker/').reply(reply)
    const wrapper = await mountAndOpen(userTemplate())
    await wrapper.find('button').trigger('click')
    await flushPromises()

    await wrapper.setProps({
      template: userTemplate({ id: 4, slug: 'roadmap', name: 'Roadmap' }),
    })

    expect(wrapper.find('button').attributes('disabled')).toBeUndefined()

    send([400, { error: 'ERROR_TEMPLATE_BLOCKED', detail: 'Blocked.' }])
    await flushPromises()

    expect(wrapper.vm.isOpen()).toBe(true)
  })
})
