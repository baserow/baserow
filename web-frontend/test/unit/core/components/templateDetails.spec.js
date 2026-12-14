import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { defineComponent, h, provide, ref, unref } from 'vue'

import { TestApp } from '@baserow/test/helpers/testApp'
import { heldBack } from '@baserow/test/helpers/heldBack'
import { providePosthog } from '@baserow/test/helpers/posthog'
import {
  mockTemplateApplications,
  template,
} from '@baserow/test/fixtures/templates'
import TemplateDetails from '@baserow/modules/core/components/template/TemplateDetails'
import TemplateInstall from '@baserow/modules/core/components/template/TemplateInstall'
import {
  TEMPLATE_MODERATION,
  useTemplateModeration,
} from '@baserow/modules/core/composables/useTemplateModeration'

describe('TemplateDetails', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    testApp.store.commit('settings/SET_LOADED', true)
    testApp.store.commit('settings/SET_SETTINGS', {
      allow_user_templates: true,
    })
    mockTemplateApplications(testApp.mock)
  })

  afterEach(async () => {
    vi.unstubAllGlobals()
    await testApp.afterEach()
  })

  const mountComponent = async (props = {}, route = undefined) => {
    const wrapper = await testApp.mount(TemplateDetails, {
      route,
      props: { template, ...props },
      global: { stubs: { TableTemplate: true } },
    })
    await flushPromises()
    return wrapper
  }

  const mountModerated = async (shown, moderated = vi.fn(), props = {}) => {
    const Owner = defineComponent({
      setup() {
        provide(TEMPLATE_MODERATION, useTemplateModeration(moderated))
        return () => h(TemplateDetails, { template: unref(shown), ...props })
      },
    })
    const wrapper = await testApp.mount(Owner, {
      global: { stubs: { TableTemplate: true } },
    })
    await flushPromises()
    return wrapper
  }

  const applicationNames = (wrapper) =>
    wrapper.findAll('.tree__link-text').map((link) => link.text())

  const selectedTables = (wrapper) =>
    wrapper.findAll('.tree__sub-link').map((link) => link.text())

  test('replaces the default sidebar with the template details', async () => {
    const wrapper = await mountComponent({
      categories: [{ id: 1, name: 'Project management' }],
    })

    expect(wrapper.find('.sidebar').exists()).toBe(false)
    expect(wrapper.find('.layout__col-1').attributes('style')).toContain(
      'width: 320px'
    )
    expect(wrapper.find('.template-details__name').text()).toBe(
      'Project Tracker'
    )
    expect(
      wrapper.findAll('.template-details__category').map((c) => c.text())
    ).toEqual(['Project management'])
    expect(wrapper.find('.template-install').exists()).toBe(true)
  })

  test('shows the description only when the template has one', async () => {
    let wrapper = await mountComponent({
      template: { ...template, description: 'Track projects.' },
    })
    expect(wrapper.find('.template-details__description').text()).toBe(
      'Track projects.'
    )

    wrapper = await mountComponent()
    expect(wrapper.find('.template-details__description').exists()).toBe(false)
  })

  test('lists the applications by order and switches the selection', async () => {
    const wrapper = await mountComponent()

    expect(applicationNames(wrapper)).toEqual(['First', 'Second'])
    // The preview opens the first application with a page, in API order.
    expect(selectedTables(wrapper)).toEqual(['Second table'])

    await wrapper.findAll('.tree__link')[0].trigger('click')

    expect(selectedTables(wrapper)).toEqual(['First table'])
  })

  test('captures the preview, the pages viewed and how it was left', async () => {
    const posthog = providePosthog(testApp.nuxtApp)
    const now = vi.spyOn(Date, 'now').mockReturnValue(1000)
    const wrapper = await mountComponent({
      source: 'browser',
      tab: 'official',
      showBack: true,
    })

    await wrapper.findAll('.tree__link')[0].trigger('click')
    await wrapper.find('.tree__sub-link').trigger('click')
    await wrapper.find('.tree__sub-link').trigger('click')
    await wrapper.find('.template-details__back-link').trigger('click')
    now.mockReturnValue(13400)
    wrapper.unmount()
    now.mockRestore()

    const shown = {
      template_id: 5,
      template_slug: 'project-tracker',
      template_type: 'official',
    }
    expect(posthog.capture.mock.calls).toEqual([
      ['template_previewed', { ...shown, source: 'browser', tab: 'official' }],
      ['template_preview_navigated', shown],
      [
        'template_preview_closed',
        { ...shown, exit: 'back', pages_viewed: 2, seconds_in_preview: 12 },
      ],
    ])
  })

  test('captures nothing when shown without a source', async () => {
    const posthog = providePosthog(testApp.nuxtApp)
    const wrapper = await mountComponent()

    await wrapper.findAll('.tree__link')[0].trigger('click')
    await wrapper.find('.tree__sub-link').trigger('click')
    await wrapper.find('.template-install__use').trigger('click')
    await flushPromises()
    wrapper.unmount()

    expect(posthog.capture.mock.calls).toEqual([])
  })

  test('installs a user template', async () => {
    const wrapper = await mountComponent({
      template: { ...template, type: 'user', listed: true },
    })

    expect(wrapper.find('.template-details__foot').exists()).toBe(true)
    expect(wrapper.find('.template-install').exists()).toBe(true)

    await wrapper
      .find('.template-install__actions .button-icon')
      .trigger('click')
    const links = wrapper.findAll('.context__menu-item-link')
    expect(links).toHaveLength(2)
    expect(links[0].text()).toContain('templateInstall.copyLink')
  })

  test('adds the owner actions to the install menu of an own template', async () => {
    const userTemplate = {
      ...template,
      type: 'user',
      is_own: true,
      listed: false,
    }
    const wrapper = await mountComponent({
      template: userTemplate,
      ownerActions: true,
    })
    expect(wrapper.find('.template-install__use').exists()).toBe(true)

    await wrapper
      .find('.template-install__actions .button-icon')
      .trigger('click')
    const links = wrapper.findAll('.context__menu-item-link')
    expect(links.map((link) => link.text())).toStrictEqual([
      'templateDetails.editDetails',
      'templateDetails.updateContent',
      'templateInstall.download',
      'templateDetails.delete',
    ])

    await links[0].trigger('click')
    await links[1].trigger('click')

    expect(wrapper.emitted('edit')).toStrictEqual([['details'], ['content']])

    const items = wrapper.findAll('.context__menu-item')
    const last = items[items.length - 1]
    expect(last.classes()).toContain('context__menu-item--with-separator')
    const link = last.find('.context__menu-item-link--delete')
    expect(link.find('i').classes()).toContain('iconoir-bin')

    await link.trigger('click')

    expect(wrapper.emitted('delete')).toStrictEqual([[userTemplate]])
  })

  test('offers only to delete an own template while user templates are off', async () => {
    const userTemplate = {
      ...template,
      type: 'user',
      is_own: true,
      state: 'private',
      listed: false,
      can_make_public: true,
    }
    const wrapper = await mountComponent({
      template: userTemplate,
      ownerActions: true,
      deleteOnly: true,
    })

    await wrapper
      .find('.template-install__actions .button-icon')
      .trigger('click')
    const links = wrapper.findAll('.context__menu-item-link')
    expect(links.map((link) => link.text())).toStrictEqual([
      'templateInstall.download',
      'templateDetails.delete',
    ])

    await links[1].trigger('click')

    expect(wrapper.emitted('delete')).toStrictEqual([[userTemplate]])
  })

  test.each([
    ['private', ['templateDetails.makePublic'], 'make-public'],
    [
      'public',
      [
        'templateDetails.makePrivate',
        expect.stringMatching(/^templateInstall\.copyLink/),
      ],
      'make-private',
    ],
  ])(
    'offers the visibility change of a %s own template',
    async (state, labels, event) => {
      const userTemplate = {
        ...template,
        type: 'user',
        is_own: true,
        state,
        listed: state === 'public',
        can_make_public: event === 'make-public',
      }
      const wrapper = await mountComponent({
        template: userTemplate,
        ownerActions: true,
      })

      await wrapper
        .find('.template-install__actions .button-icon')
        .trigger('click')
      const links = wrapper.findAll('.context__menu-item-link')
      expect(links.map((link) => link.text())).toStrictEqual([
        'templateDetails.editDetails',
        'templateDetails.updateContent',
        ...labels,
        'templateInstall.download',
        'templateDetails.delete',
      ])
      await links[2].trigger('click')
      expect(wrapper.emitted(event)).toStrictEqual([[userTemplate]])
    }
  )

  test.each([
    [false, []],
    [
      true,
      [
        'templateInstall.download',
        'templateDetails.changeBlockReason',
        'templatesAdmin.unblock',
      ],
    ],
  ])(
    'shows the owner of a blocked template, staff %s, what they may do',
    async (isStaff, staffActions) => {
      testApp.authenticate({
        id: 1,
        preferences: {},
        completed_onboarding: true,
        is_staff: isStaff,
      })
      const wrapper = await mountModerated(
        { ...template, type: 'user', state: 'blocked', is_own: true },
        vi.fn(),
        { ownerActions: true }
      )

      expect(wrapper.find('.template-details__state').exists()).toBe(true)
      expect(wrapper.find('.template-install__actions .button').exists()).toBe(
        isStaff
      )
      await wrapper
        .find('.template-install__actions .button-icon')
        .trigger('click')
      expect(
        wrapper.findAll('.context__menu-item-link').map((link) => link.text())
      ).toStrictEqual([
        'templateDetails.editDetails',
        'templateDetails.updateContent',
        ...staffActions,
        'templateDetails.delete',
      ])
    }
  )

  describe('copy item', () => {
    const token = 'a'.repeat(64)
    const sharing = ['templateInstall.copyLink', '/template/project-tracker']
    const privateLink = [
      'templateInstall.copyPrivateLink',
      `/template/project-tracker/private-link/${token}`,
    ]
    const author = { type: 'user', is_own: true, private_link_token: token }
    const admin = { type: 'user', is_own: false, private_link_token: null }
    const other = { type: 'user', state: null }
    const listed = { state: 'public', listed: true }
    const pendingEdit = { state: 'in_review', listed: true }
    const unlisted = { state: 'private', listed: false }

    test.each([
      ['author', 'listed', { ...author, ...listed }, false, sharing],
      ['author', 'pending edit', { ...author, ...pendingEdit }, false, sharing],
      [
        'author',
        'private link',
        { ...author, ...unlisted },
        false,
        privateLink,
      ],
      [
        'author',
        'neither',
        { ...author, ...unlisted, private_link_token: null },
        false,
        null,
      ],
      [
        'author',
        'blocked',
        { ...author, state: 'blocked', listed: false },
        false,
        null,
      ],
      [
        'author on its link page',
        'listed',
        { ...author, ...listed },
        true,
        sharing,
      ],
      [
        'author on its link page',
        'private link',
        { ...author, ...unlisted },
        true,
        privateLink,
      ],
      ['admin', 'pending edit', { ...admin, ...pendingEdit }, false, sharing],
      ['admin', 'private', { ...admin, ...unlisted }, false, null],
      ['other', 'listed', { ...other, listed: true }, false, sharing],
      [
        'other on a private link page',
        'listed',
        { ...other, listed: true },
        true,
        sharing,
      ],
      [
        'other on a private link page',
        'private link',
        { ...other, listed: false },
        true,
        null,
      ],
      ['anyone', 'official', {}, false, sharing],
    ])(
      'of the %s on a %s template',
      async (_viewer, _shown, fields, onLinkPage, expected) => {
        vi.stubGlobal('navigator', {
          clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
        })
        const wrapper = await mountComponent(
          {
            template: { ...template, ...fields },
            ownerActions: fields.is_own === true && !onLinkPage,
          },
          onLinkPage ? privateLink[1] : '/template/project-tracker'
        )

        const more = wrapper.find('.template-install__actions .button-icon')
        if (more.exists()) {
          await more.trigger('click')
        }
        const items = wrapper
          .findAll('.context__menu-item-link')
          .filter((link) => link.text().startsWith('templateInstall.copy'))
        expect(items.map((link) => link.text())).toStrictEqual(
          expected ? [expect.stringMatching(`^${expected[0]}`)] : []
        )
        if (expected) {
          await items[0].trigger('click')
          const [url] = navigator.clipboard.writeText.mock.calls[0]
          expect(new URL(url).pathname).toBe(expected[1])
        }
      }
    )
  })

  const menuLabels = async (wrapper) => {
    await wrapper
      .find('.template-install__actions .button-icon')
      .trigger('click')
    return wrapper
      .findAll('.context__menu-item-link')
      .map((link) => link.text())
  }

  test.each([
    [true, { type: 'user' }, true],
    [true, { type: 'user', is_own: true }, true],
    [true, {}, false],
    [false, { type: 'user' }, false],
  ])(
    'offers Block to staff (%s) on %o: %s',
    async (isStaff, fields, offered) => {
      testApp.authenticate({ id: 1, preferences: {}, is_staff: isStaff })
      const wrapper = await mountModerated({ ...template, ...fields })

      expect((await menuLabels(wrapper)).includes('templatesAdmin.block')).toBe(
        offered
      )
    }
  )

  const clickMenuItem = async (wrapper, label) => {
    await menuLabels(wrapper)
    await wrapper
      .findAll('.context__menu-item-link')
      .find((link) => link.text() === label)
      .trigger('click')
    await flushPromises()
  }

  const submitReason = async (reason, button) => {
    const input = document.body.querySelector('.user-template-modal input')
    const shown = input.value
    input.value = reason
    input.dispatchEvent(new Event('input'))
    await flushPromises()
    ;[...document.body.querySelectorAll('.user-template-modal button')]
      .find((element) => element.textContent.includes(button))
      .click()
    await flushPromises()
    return shown
  }

  test('lets staff block a template, change the reason and unblock it', async () => {
    testApp.authenticate({ id: 1, preferences: {}, is_staff: true })
    testApp.mock
      .onPost('/admin/templates/5/block/')
      .reply(200, { state: 'blocked', reason: 'Spam' })
    testApp.mock
      .onPost('/admin/templates/5/unblock/')
      .reply(200, { state: 'private', reason: null })
    const shown = ref({ ...template, type: 'user', revision_id: 4 })
    const states = [
      { state: 'blocked', reason: 'Spam', revision_id: 6 },
      { state: 'blocked', reason: 'Spam, again', revision_id: 6 },
      { state: 'private', reason: null, revision_id: 6 },
    ]
    const moderated = vi.fn(() => {
      shown.value = {
        ...shown.value,
        ...states[moderated.mock.calls.length - 1],
      }
    })
    const wrapper = await mountModerated(shown, moderated)

    await clickMenuItem(wrapper, 'templatesAdmin.block')
    await submitReason('Spam', 'rejectTemplateModal.block')
    expect(wrapper.find('.template-details__state').exists()).toBe(true)
    expect(await menuLabels(wrapper)).toStrictEqual([
      'templateInstall.download',
      'templateDetails.changeBlockReason',
      'templatesAdmin.unblock',
    ])

    await clickMenuItem(wrapper, 'templateDetails.changeBlockReason')
    expect(
      await submitReason('Spam, again', 'rejectTemplateModal.changeBlockReason')
    ).toBe('Spam')
    await clickMenuItem(wrapper, 'templatesAdmin.unblock')

    expect(
      testApp.mock.history.post.map(({ url, data }) => [url, data])
    ).toStrictEqual([
      [
        '/admin/templates/5/block/',
        JSON.stringify({ revision_id: 4, reason: 'Spam' }),
      ],
      [
        '/admin/templates/5/block/',
        JSON.stringify({ revision_id: 6, reason: 'Spam, again' }),
      ],
      ['/admin/templates/5/unblock/', JSON.stringify({ revision_id: 6 })],
    ])
    expect(testApp.store.state.toast.items).toMatchObject([
      { type: 'success', title: 'templateDetails.blockReasonChangedTitle' },
      { type: 'success', title: 'templateDetails.blockedTitle' },
    ])
    expect(wrapper.find('.template-details__state').exists()).toBe(false)
    expect(await menuLabels(wrapper)).toContain('templatesAdmin.block')
  })

  test.each([['block'], ['unblock']])(
    'shows the template again when its %s is refused as outdated',
    async (action) => {
      testApp.authenticate({ id: 1, preferences: {}, is_staff: true })
      testApp.dontFailOnErrorResponses()
      testApp.mock
        .onPost(`/admin/templates/5/${action}/`)
        .reply(400, { error: 'ERROR_TEMPLATE_UPDATED', detail: 'Updated.' })
      const moderated = vi.fn()
      const wrapper = await mountModerated(
        { ...template, type: 'user', state: 'blocked', reason: 'Spam' },
        moderated
      )

      if (action === 'block') {
        await clickMenuItem(wrapper, 'templateDetails.changeBlockReason')
        await submitReason(
          'Spam, again',
          'rejectTemplateModal.changeBlockReason'
        )
      } else {
        await clickMenuItem(wrapper, 'templatesAdmin.unblock')
      }

      expect(moderated).toHaveBeenCalledTimes(1)
      expect(
        testApp.store.state.toast.items.map(({ title }) => title)
      ).toStrictEqual(['templatesAdmin.changedTitle'])
    }
  )

  test('tells only that the template changed when staff block one deleted since', async () => {
    testApp.authenticate({ id: 1, preferences: {}, is_staff: true })
    testApp.dontFailOnErrorResponses()
    testApp.mock
      .onPost('/admin/templates/5/block/')
      .reply(404, { error: 'ERROR_TEMPLATE_DOES_NOT_EXIST', detail: 'Gone.' })
    const wrapper = await mountModerated({ ...template, type: 'user' }, vi.fn())

    await clickMenuItem(wrapper, 'templatesAdmin.block')
    await submitReason('Spam', 'rejectTemplateModal.block')

    expect(
      testApp.store.state.toast.items.map(({ title }) => title)
    ).toStrictEqual(['templatesAdmin.changedTitle'])
  })

  test('lets staff run one block or unblock of a template at a time', async () => {
    testApp.authenticate({ id: 1, preferences: {}, is_staff: true })
    const unblocked = heldBack()
    testApp.mock.onPost('/admin/templates/5/unblock/').reply(unblocked.reply)
    const moderated = vi.fn()
    const wrapper = await mountModerated(
      { ...template, type: 'user', state: 'blocked', reason: 'Spam' },
      moderated
    )

    await clickMenuItem(wrapper, 'templatesAdmin.unblock')
    await clickMenuItem(wrapper, 'templateDetails.changeBlockReason')
    await clickMenuItem(wrapper, 'templatesAdmin.unblock')
    unblocked.send([200, { state: 'private', reason: null }])
    await flushPromises()

    expect(document.body.querySelector('.user-template-modal input')).toBe(null)
    expect(testApp.mock.history.post.map(({ url }) => url)).toStrictEqual([
      '/admin/templates/5/unblock/',
    ])
    expect(moderated).toHaveBeenCalledTimes(1)
  })

  test('keeps the next moderation waiting until the template was shown again', async () => {
    testApp.authenticate({ id: 1, preferences: {}, is_staff: true })
    testApp.mock
      .onPost('/admin/templates/5/unblock/')
      .reply(200, { state: 'private', reason: null })
    const shownAgain = heldBack()
    const wrapper = await mountModerated(
      { ...template, type: 'user', state: 'blocked', reason: 'Spam' },
      () => shownAgain.reply()
    )

    await clickMenuItem(wrapper, 'templatesAdmin.unblock')
    await clickMenuItem(wrapper, 'templatesAdmin.unblock')
    shownAgain.send()
    await flushPromises()

    expect(testApp.mock.history.post.map(({ url }) => url)).toStrictEqual([
      '/admin/templates/5/unblock/',
    ])
  })

  test('shows "You" as author of an own template, by the server', async () => {
    const shown = { ...template, type: 'user', author_name: 'Ada' }
    const own = await mountComponent({
      template: { ...shown, is_own: true, state: 'private' },
    })
    expect(own.find('.template-details__author-name').text()).toBe(
      'templateDetails.you'
    )

    const other = await mountComponent({ template: { ...shown, state: null } })
    expect(other.find('.template-details__author-name').text()).toBe('Ada')
  })

  test.each([
    ['in_review', false, true],
    ['in_review', true, false],
  ])(
    'tells the owner of a %s template (listed: %s) that only they see it: %s',
    async (state, listed, shown) => {
      const wrapper = await mountComponent({
        template: {
          ...template,
          type: 'user',
          author_name: 'Ada',
          is_own: true,
          state,
          listed,
        },
      })

      expect(wrapper.find('.template-details__private').exists()).toBe(shown)
    }
  )

  test('offers to submit a listed rejected own template for review again', async () => {
    const userTemplate = {
      ...template,
      type: 'user',
      state: 'rejected',
      can_make_public: true,
      make_public_needs_review: true,
      listed: true,
    }
    const wrapper = await mountComponent({
      template: userTemplate,
      ownerActions: true,
    })

    await wrapper
      .find('.template-install__actions .button-icon')
      .trigger('click')
    const links = wrapper.findAll('.context__menu-item-link')
    expect(links.map((link) => link.text()).slice(2, 4)).toStrictEqual([
      'templateDetails.submitForReviewAgain',
      'templateDetails.makePrivate',
    ])

    await links[2].trigger('click')
    await links[3].trigger('click')

    expect(wrapper.emitted('make-public')).toStrictEqual([[userTemplate]])
    expect(wrapper.emitted('make-private')).toStrictEqual([[userTemplate]])
  })

  test('installs the latest revision only of an own template', async () => {
    const userTemplate = { ...template, type: 'user' }
    const other = await mountComponent({ template: userTemplate })
    expect(other.findComponent(TemplateInstall).props('latest')).toBe(false)

    const own = await mountComponent({
      template: userTemplate,
      ownerActions: true,
    })
    expect(own.findComponent(TemplateInstall).props('latest')).toBe(true)
  })

  test('installs the latest revision of an own template opened by its link', async () => {
    const own = await mountComponent({
      template: { ...template, type: 'user', is_own: true, listed: true },
    })
    expect(own.findComponent(TemplateInstall).props('latest')).toBe(true)
  })

  test('shows the back link only when asked and emits back', async () => {
    const withoutBack = await mountComponent()
    expect(withoutBack.find('.template-details__back-link').exists()).toBe(
      false
    )

    const withBack = await mountComponent({ showBack: true })
    await withBack.find('.template-details__back-link').trigger('click')

    expect(withBack.emitted('back')).toHaveLength(1)
  })
})
