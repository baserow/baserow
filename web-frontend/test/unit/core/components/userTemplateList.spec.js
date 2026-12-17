import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import { heldBack } from '@baserow/test/helpers/heldBack'
import { providePosthog } from '@baserow/test/helpers/posthog'
import { toastsOfType } from '@baserow/test/helpers/store'
import UserTemplateList from '@baserow/modules/core/components/template/UserTemplateList'
import InfiniteScroll from '@baserow/modules/core/components/helpers/InfiniteScroll'

const userTemplate = (id, name, state = 'private', extra = {}) => ({
  id,
  type: 'user',
  is_own: true,
  name,
  slug: `${name.toLowerCase().replace(/ /g, '-')}-a1b2c3`,
  description: `${name} description`,
  icon: 'iconoir-table',
  revision_id: id + 10,
  workspace_id: 100 + id,
  open_application: null,
  categories: [],
  state,
  listed: state === 'public',
  reason: null,
  created_on: '2026-10-01T10:00:00Z',
  updated_on: '2026-10-01T10:00:00Z',
  ...extra,
})

const page = (templates, count = templates.length) => ({
  count,
  next: null,
  previous: null,
  results: templates,
})

describe('UserTemplateList', () => {
  let testApp = null
  let requests = []

  // Replies with the given pages in order and records the paging and search of
  // each request, which always asks for the user's own templates. A page can be
  // a function returning the reply, for example a promise of it.
  const mockPages = (...pages) => {
    pages.forEach((data) => {
      testApp.mock.onGet('/templates/').replyOnce((config) => {
        const { view, type, owned, ...query } = config.params
        expect({ view, type, owned }).toStrictEqual({
          view: 'flat',
          type: 'user',
          owned: true,
        })
        requests.push(query)
        return typeof data === 'function' ? data() : [200, data]
      })
    })
  }

  beforeEach(async () => {
    testApp = new TestApp()
    requests = []
    // The templates are listed to their signed-in owner.
    testApp.authenticate({ id: 1, preferences: {}, completed_onboarding: true })
    const { store } = testApp
    await store.dispatch('workspace/forceCreate', { id: 1, name: 'Acme' })
    await store.dispatch('application/forceCreate', {
      id: 11,
      name: 'CRM',
      type: 'database',
      tables: [],
      workspace: { id: 1 },
    })
  })

  afterEach(async () => {
    vi.useRealTimers()
    await testApp.afterEach()
  })

  const mountComponent = async (props = {}) => {
    const wrapper = await testApp.mount(UserTemplateList, { props })
    await flushPromises()
    return wrapper
  }

  const rowNames = (wrapper) =>
    wrapper.findAll('.user-template-list__name-title').map((el) => el.text())

  test('lists the templates with their state and description', async () => {
    mockPages(
      page([
        userTemplate(1, 'Sprint Tracker', 'public', {
          icon: 'iconoir-bookmark-empty',
        }),
        userTemplate(2, 'Content Calendar', 'rejected', {
          reason: 'Contains personal data.',
          description: '',
        }),
        userTemplate(3, 'Client Onboarding', 'private'),
        userTemplate(4, 'Growth Playbook', 'blocked'),
        userTemplate(5, 'Launch Plan', 'in_review'),
      ])
    )
    const wrapper = await mountComponent()

    expect(requests).toStrictEqual([{ offset: 0, limit: 20 }])
    expect(wrapper.find('.user-template-list__title').text()).toBe(
      'userTemplateList.count - 5'
    )
    expect(rowNames(wrapper)).toStrictEqual([
      'Sprint Tracker',
      'Content Calendar',
      'Client Onboarding',
      'Growth Playbook',
      'Launch Plan',
    ])
    expect(wrapper.get('.user-template-list__icon i').classes()).toContain(
      'iconoir-bookmark'
    )
    expect(
      wrapper.findAll('.user-template-list__description').map((el) => el.text())
    ).toStrictEqual([
      'Sprint Tracker description',
      'Client Onboarding description',
      'Growth Playbook description',
      'Launch Plan description',
    ])

    const badges = wrapper.findAll('.badge')
    expect(badges.map((badge) => badge.text())).toStrictEqual([
      'userTemplateList.statePublic',
      'userTemplateList.stateRejected',
      'userTemplateList.statePrivate',
      'userTemplateList.stateBlocked',
      'userTemplateList.stateInReview',
    ])
    expect(badges.map((badge) => badge.classes())).toStrictEqual([
      expect.arrayContaining(['badge--green']),
      expect.arrayContaining(['badge--red']),
      expect.arrayContaining(['badge--neutral']),
      expect.arrayContaining(['badge--red']),
      expect.arrayContaining(['badge--yellow']),
    ])
    expect(wrapper.find('.template-empty-state').exists()).toBe(false)
  })

  test.each([
    ['in_review', true, 'stateInReview', true],
    ['public', true, 'statePublic', false],
    ['in_review', false, 'stateInReview', false],
  ])(
    'shows that a %s template (listed: %s) is still listed',
    async (state, listed, label, shown) => {
      mockPages(page([userTemplate(1, 'Sprint Tracker', state, { listed })]))
      const wrapper = await mountComponent()

      expect(
        wrapper.findAll('.badge').map((badge) => badge.text())
      ).toStrictEqual([
        `userTemplateList.${label}`,
        ...(shown ? ['userTemplateList.stateListed'] : []),
      ])
    }
  )

  test('shows how many times each template was used', async () => {
    mockPages(
      page([
        userTemplate(1, 'Sprint Tracker', 'public', { install_count: 0 }),
        userTemplate(2, 'Launch Plan', 'public', { install_count: 1 }),
        userTemplate(3, 'Growth Playbook', 'private', { install_count: 7 }),
      ])
    )
    const wrapper = await mountComponent()

    expect(
      wrapper.findAll('.user-template-list__used-count').map((el) => el.text())
    ).toStrictEqual(['0', '1', '7'])
    expect(
      wrapper.findAll('.user-template-list__used').map((el) => el.text())
    ).toStrictEqual(['0 times', '1 time', '7 times'])
  })

  test('shows the empty state when the user has no templates', async () => {
    mockPages(page([]))
    const wrapper = await mountComponent()

    expect(wrapper.find('.template-empty-state__title').text()).toBe(
      'userTemplateList.emptyTitle'
    )
    expect(wrapper.find('.template-empty-state__icon i').classes()).toContain(
      'iconoir-box'
    )
    expect(wrapper.find('.user-template-list__table').exists()).toBe(false)
    // Nothing to search in.
    expect(wrapper.find('.user-template-list__search').exists()).toBe(false)

    await wrapper.find('.template-empty-state .button').trigger('click')
    expect(wrapper.emitted('create')).toHaveLength(1)
  })

  test('shows only the loading state until the list is loaded', async () => {
    const firstPage = heldBack()
    testApp.mock.onGet('/templates/').replyOnce(firstPage.reply)
    const wrapper = await testApp.mount(UserTemplateList, { props: {} })
    await flushPromises()

    expect(wrapper.find('.user-template-list__loading').exists()).toBe(true)
    expect(wrapper.find('.user-template-list__toolbar').exists()).toBe(false)
    expect(wrapper.find('.template-empty-state').exists()).toBe(false)

    firstPage.send([200, page([])])
    await flushPromises()

    expect(wrapper.find('.user-template-list__loading').exists()).toBe(false)
    expect(wrapper.find('.template-empty-state').exists()).toBe(true)
  })

  test('shows a state that it does not know as it is', async () => {
    mockPages(page([userTemplate(1, 'Sprint Tracker', 'archived')]))
    const wrapper = await mountComponent()

    expect(rowNames(wrapper)).toStrictEqual(['Sprint Tracker'])
    expect(wrapper.find('.badge').text()).toBe('archived')
    expect(wrapper.find('.badge').classes()).toContain('badge--neutral')
  })

  test('shows an error when the list could not be loaded', async () => {
    testApp.mock.onGet('/templates/').replyOnce(500)
    mockPages(page([userTemplate(1, 'Sprint Tracker')]))
    const wrapper = await mountComponent()

    expect(wrapper.find('.template-empty-state__title').text()).toBe(
      'userTemplateList.errorTitle'
    )
    expect(wrapper.text()).not.toContain('userTemplateList.emptyTitle')

    await wrapper.find('.template-empty-state .button').trigger('click')
    await flushPromises()

    expect(wrapper.find('.template-empty-state').exists()).toBe(false)
    expect(rowNames(wrapper)).toStrictEqual(['Sprint Tracker'])
  })

  describe('without a workspace to create a template from', () => {
    const toolbarButton = (wrapper) =>
      wrapper.find('.user-template-list__toolbar .button')

    // The reason is shown as the tooltip of the disabled button.
    const tooltip = async (wrapper) => {
      await toolbarButton(wrapper).element.parentElement.dispatchEvent(
        new MouseEvent('mouseenter')
      )
      return document.body.querySelector('.tooltip__content')?.textContent
    }

    const scenarios = [
      ['no workspaces', 'userTemplateList.noWorkspace'],
      ['only empty workspaces', 'userTemplateList.noContent'],
    ]

    const setUp = (scenario) => {
      if (scenario === 'no workspaces') {
        testApp.store.commit('workspace/DELETE_ITEM', 1)
      } else {
        testApp.store.commit('application/DELETE_ITEM', 11)
      }
    }

    test.each(scenarios)(
      'explains the empty state with %s',
      async (scenario, reason) => {
        setUp(scenario)
        mockPages(page([]))
        const wrapper = await mountComponent()

        expect(wrapper.find('.template-empty-state__description').text()).toBe(
          reason
        )
        expect(wrapper.find('.template-empty-state .button').exists()).toBe(
          false
        )
      }
    )

    test.each(scenarios)(
      'disables the button of the list with %s',
      async (scenario, reason) => {
        setUp(scenario)
        mockPages(page([userTemplate(1, 'Sprint Tracker')]))
        const wrapper = await mountComponent()

        expect(toolbarButton(wrapper).attributes('disabled')).toBeDefined()
        expect(await tooltip(wrapper)).toBe(reason)

        await toolbarButton(wrapper).trigger('click')
        expect(wrapper.emitted('create')).toBeUndefined()
      }
    )

    test("doesn't fetch the permissions of the workspaces", async () => {
      mockPages(page([userTemplate(1, 'Sprint Tracker')]))
      await mountComponent()

      expect(
        testApp.mock.history.get.filter((r) => r.url.includes('/permissions/'))
      ).toStrictEqual([])
    })

    test('enables the button of the list with a workspace with content', async () => {
      mockPages(page([userTemplate(1, 'Sprint Tracker')]))
      const wrapper = await mountComponent()

      expect(toolbarButton(wrapper).attributes('disabled')).toBeUndefined()
      expect(await tooltip(wrapper)).toBeUndefined()

      await toolbarButton(wrapper).trigger('click')
      expect(wrapper.emitted('create')).toHaveLength(1)
    })
  })

  test('searches on the server after typing stops', async () => {
    mockPages(
      page([userTemplate(1, 'Sprint Tracker'), userTemplate(2, 'Calendar')]),
      page([userTemplate(1, 'Sprint Tracker')]),
      page([])
    )
    const wrapper = await mountComponent()
    vi.useFakeTimers()

    const input = wrapper.find('.user-template-list__search input')
    await input.setValue('spr')
    await input.setValue('sprint')
    expect(requests).toHaveLength(1)

    await vi.runAllTimersAsync()
    await flushPromises()

    expect(requests).toStrictEqual([
      { offset: 0, limit: 20 },
      { offset: 0, limit: 20, search: 'sprint' },
    ])
    expect(rowNames(wrapper)).toStrictEqual(['Sprint Tracker'])

    // No matches is not the same as no templates at all.
    await input.setValue('nothing')
    await vi.runAllTimersAsync()
    await flushPromises()

    expect(requests[2]).toStrictEqual({
      offset: 0,
      limit: 20,
      search: 'nothing',
    })
    expect(wrapper.find('.template-empty-state__title').text()).toBe(
      'templateEmptyState.noResultsTitle'
    )
    expect(wrapper.find('.template-empty-state__icon i').classes()).toContain(
      'iconoir-search'
    )
    // The search stays available and the table is replaced.
    expect(wrapper.find('.user-template-list__search').exists()).toBe(true)
    expect(wrapper.find('.user-template-list__table').exists()).toBe(false)
  })

  test('loads the next page when scrolled to the end', async () => {
    const firstPage = Array.from({ length: 20 }, (_, i) =>
      userTemplate(i + 1, `Template ${i + 1}`)
    )
    mockPages(page(firstPage, 21), page([userTemplate(21, 'Template 21')], 21))
    const wrapper = await mountComponent()

    expect(rowNames(wrapper)).toHaveLength(20)

    wrapper.findComponent(InfiniteScroll).vm.$emit('load-next-page', 2)
    await flushPromises()

    expect(requests).toStrictEqual([
      { offset: 0, limit: 20 },
      { offset: 20, limit: 20 },
    ])
    expect(rowNames(wrapper)).toHaveLength(21)
    expect(rowNames(wrapper)[20]).toBe('Template 21')
  })

  test('emits the template of a clicked row', async () => {
    const template = userTemplate(1, 'Sprint Tracker')
    mockPages(page([template]))
    const wrapper = await mountComponent()

    await wrapper
      .find('.user-template-list__row:not(.user-template-list__row--head)')
      .trigger('click')

    expect(wrapper.emitted('selected')).toStrictEqual([[template]])

    const name = wrapper.find('.user-template-list__name[role="button"]')
    expect(name.attributes('tabindex')).toBe('0')

    await name.trigger('keydown', { key: 'Enter' })
    await name.trigger('keydown', { key: ' ' })

    expect(wrapper.emitted('selected')).toStrictEqual([
      [template],
      [template],
      [template],
    ])
  })

  test('opens the actions of a row without selecting it', async () => {
    const templates = [
      userTemplate(1, 'Sprint Tracker'),
      userTemplate(2, 'Growth Playbook', 'blocked'),
    ]
    mockPages(page(templates))
    const wrapper = await mountComponent()
    const actionButtons = wrapper.findAll('.user-template-list__more')

    // Any state, blocked included, can be updated.
    expect(actionButtons).toHaveLength(2)

    await actionButtons[1].trigger('keydown', { key: 'Enter' })
    await actionButtons[1].trigger('click')

    expect(wrapper.emitted('selected')).toBeUndefined()

    const links = wrapper.findAll('.context__menu-item-link')
    expect(links.map((link) => link.text())).toStrictEqual([
      'userTemplateList.editDetails',
      'userTemplateList.updateContent',
      'userTemplateList.delete',
    ])
    expect(wrapper.findAll('.context__menu-item').at(-1).classes()).toContain(
      'context__menu-item--with-separator'
    )

    await links[1].trigger('click')
    expect(wrapper.emitted('edit')).toStrictEqual([[templates[1], 'content']])

    await actionButtons[0].trigger('click')
    await wrapper.findAll('.context__menu-item-link')[0].trigger('click')
    expect(wrapper.emitted('edit')[1]).toStrictEqual([templates[0], 'details'])
    expect(wrapper.emitted('selected')).toBeUndefined()
  })

  // The job a download request starts, or gets when one already runs.
  const downloadJob = (id, template) => ({
    id,
    type: 'download_user_template',
    state: 'pending',
    progress_percentage: 0,
    human_readable_error: '',
    slug: template.slug,
    revision_id: template.revision_id,
    template_name: template.name,
  })

  const downloadUrl = /^\/templates\/([\w-]+)\/download\/$/

  // Replies to the download request of each template, when the test resolves it.
  const holdDownloadRequests = () => {
    const replies = {}
    testApp.mock.onPost(downloadUrl).reply((config) => {
      const slug = config.url.match(downloadUrl)[1]
      return new Promise((resolve) => {
        replies[slug] = resolve
      })
    })
    return replies
  }

  const downloadRequests = () =>
    testApp.mock.history.post
      .filter((request) => downloadUrl.test(request.url))
      .map((request) => ({
        slug: request.url.match(downloadUrl)[1],
        ...JSON.parse(request.data),
      }))

  const downloadToasts = () => toastsOfType(testApp.store, 'downloadTemplate')

  const menuLink = (wrapper, text) =>
    wrapper
      .findAll('.context__menu-item-link')
      .find((link) => link.text() === text)

  // The click doesn't bubble, so that only the item handles it. In the tests the
  // menu is rendered again with a new element, which its check of the clicks
  // outside of it would take as one.
  const clickDownload = async (wrapper) => {
    menuLink(wrapper, 'userTemplateList.download').element.dispatchEvent(
      new MouseEvent('click', { bubbles: false, cancelable: true })
    )
    await flushPromises()
  }

  test('downloads the shown revision of a row, then closes its actions', async () => {
    const posthog = providePosthog(testApp.nuxtApp)
    const templates = [
      userTemplate(1, 'Sprint Tracker'),
      userTemplate(2, 'Growth Playbook'),
    ]
    mockPages(page(templates))
    const replies = holdDownloadRequests()
    const wrapper = await mountComponent()
    const context = wrapper.findComponent({ name: 'Context' }).vm

    await wrapper.findAll('.user-template-list__more')[1].trigger('click')
    await clickDownload(wrapper)

    expect(downloadRequests()).toStrictEqual([
      { slug: 'growth-playbook-a1b2c3', revision_id: 12 },
    ])

    replies['growth-playbook-a1b2c3']([202, downloadJob(20, templates[1])])
    await flushPromises()

    expect(downloadToasts()).toHaveLength(1)
    expect(context.isOpen()).toBe(false)
    expect(wrapper.emitted('selected')).toBeUndefined()
    expect(posthog.capture.mock.calls).toEqual([
      [
        'template_download_requested',
        expect.objectContaining({
          template_id: templates[1].id,
          source: 'browser',
        }),
      ],
    ])
  })

  test('keeps the actions of another row open when a download starts', async () => {
    const templates = [
      userTemplate(1, 'Sprint Tracker'),
      userTemplate(2, 'Growth Playbook'),
    ]
    mockPages(page(templates))
    const replies = holdDownloadRequests()
    const wrapper = await mountComponent()
    const context = wrapper.findComponent({ name: 'Context' }).vm
    const actionButtons = wrapper.findAll('.user-template-list__more')

    await actionButtons[1].trigger('click')
    await clickDownload(wrapper)

    // While the job is requested, the actions of the other row are opened.
    await actionButtons[0].trigger('click')
    expect(context.isOpen()).toBe(true)

    replies['growth-playbook-a1b2c3']([202, downloadJob(20, templates[1])])
    await flushPromises()

    expect(downloadToasts()).toHaveLength(1)
    expect(context.isOpen()).toBe(true)
    await menuLink(wrapper, 'userTemplateList.editDetails').trigger('click')
    expect(wrapper.emitted('edit')).toStrictEqual([[templates[0], 'details']])
  })

  test('requests another row while a request runs', async () => {
    const templates = [
      userTemplate(1, 'Sprint Tracker'),
      userTemplate(2, 'Growth Playbook'),
    ]
    mockPages(page(templates))
    holdDownloadRequests()
    const wrapper = await mountComponent()
    const actionButtons = wrapper.findAll('.user-template-list__more')
    const isLoading = () =>
      menuLink(wrapper, 'userTemplateList.download')
        .classes()
        .includes('context__menu-item-link--loading')

    await actionButtons[1].trigger('click')
    await clickDownload(wrapper)
    expect(isLoading()).toBe(true)

    // The other row's item isn't loading, and its click requests it too.
    await actionButtons[0].trigger('click')
    expect(isLoading()).toBe(false)
    await clickDownload(wrapper)
    expect(downloadRequests().map((request) => request.slug)).toStrictEqual([
      'growth-playbook-a1b2c3',
      'sprint-tracker-a1b2c3',
    ])
    expect(isLoading()).toBe(true)
  })

  test('asks to delete a template with the last action', async () => {
    const templates = [
      userTemplate(1, 'Sprint Tracker'),
      userTemplate(2, 'Growth Playbook', 'blocked'),
    ]
    mockPages(page(templates))
    const wrapper = await mountComponent()

    await wrapper.findAll('.user-template-list__more')[1].trigger('click')
    const items = wrapper.findAll('.context__menu-item')
    const last = items[items.length - 1]

    expect(last.classes()).toContain('context__menu-item--with-separator')
    const link = last.find('.context__menu-item-link')
    expect(link.classes()).toContain('context__menu-item-link--delete')
    expect(link.find('i').classes()).toContain('iconoir-bin')
    expect(link.text()).toBe('userTemplateList.delete')

    await link.trigger('click')

    // Any state, blocked included, can be deleted.
    expect(wrapper.emitted('delete')).toStrictEqual([[templates[1]]])
    expect(wrapper.emitted('selected')).toBeUndefined()
  })

  test.each([
    [false, ['userTemplateList.makePublic'], ['make-public']],
    [
      true,
      [
        'userTemplateList.submitForReviewAgain',
        'userTemplateList.makePrivate',
        'templateInstall.copyLink copied.label',
      ],
      ['make-public', 'make-private'],
    ],
  ])(
    'offers to make a rejected template (listed: %s) public or private',
    async (listed, visibilityLabels, events) => {
      const template = userTemplate(1, 'Sprint Tracker', 'rejected', {
        can_make_public: true,
        make_public_needs_review: true,
        listed,
      })
      mockPages(page([template]))
      const wrapper = await mountComponent()
      const openMenu = async () => {
        await wrapper.find('.user-template-list__more').trigger('click')
        return wrapper.findAll('.context__menu-item-link')
      }

      const links = await openMenu()
      expect(links.map((link) => link.text())).toStrictEqual([
        'userTemplateList.editDetails',
        'userTemplateList.updateContent',
        ...visibilityLabels,
        'userTemplateList.download',
        'userTemplateList.delete',
      ])
      await links[2].trigger('click')
      if (listed) {
        await (await openMenu())[3].trigger('click')
      }
      await flushPromises()

      for (const event of ['make-public', 'make-private']) {
        expect(wrapper.emitted(event)).toStrictEqual(
          events.includes(event) ? [[template]] : undefined
        )
      }
      // The modal makes the change, not the list.
      expect(testApp.mock.history.patch).toHaveLength(0)
    }
  )

  describe('copy item', () => {
    const token = 'a'.repeat(64)
    const slug = 'sprint-tracker-a1b2c3'
    const sharing = ['templateInstall.copyLink', `/template/${slug}`]
    const privateLink = [
      'templateInstall.copyPrivateLink',
      `/template/${slug}/private-link/${token}`,
    ]

    test.each([
      ['listed', 'public', { private_link_token: token }, sharing],
      ['private link', 'private', { private_link_token: token }, privateLink],
    ])('of a %s template', async (_shown, state, fields, expected) => {
      vi.stubGlobal('navigator', {
        clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
      })
      mockPages(page([userTemplate(1, 'Sprint Tracker', state, fields)]))
      const wrapper = await mountComponent()

      await wrapper.find('.user-template-list__more').trigger('click')
      const items = wrapper
        .findAll('.context__menu-item-link')
        .filter((link) => link.text().startsWith('templateInstall.copy'))
      expect(items.map((link) => link.text())).toStrictEqual(
        expected ? [expect.stringMatching(`^${expected[0]}`)] : []
      )
      if (expected) {
        await items[0].trigger('click')
        await flushPromises()
        const [url] = navigator.clipboard.writeText.mock.calls[0]
        expect(new URL(url).pathname).toBe(expected[1])
      }
      vi.unstubAllGlobals()
    })
  })

  test('manages the private link of a row and shows it in the row', async () => {
    const templates = [
      userTemplate(1, 'Sprint Tracker'),
      userTemplate(2, 'Growth Playbook', 'blocked'),
    ]
    mockPages(page(templates))
    testApp.mock
      .onPatch(`/templates/${templates[0].slug}/`)
      .reply(200, { ...templates[0], private_link_token: 'a'.repeat(64) })
    const wrapper = await mountComponent()
    const linkButtons = wrapper.findAll('.user-template-list__link')

    expect(linkButtons).toHaveLength(1)
    expect(linkButtons[0].classes()).not.toContain(
      'user-template-list__link--shared'
    )

    await linkButtons[0].trigger('click')
    await wrapper
      .find('.user-template-private-link__empty button')
      .trigger('click')
    await flushPromises()

    expect(wrapper.emitted('selected')).toBeUndefined()
    expect(wrapper.find('.user-template-list__link').classes()).toContain(
      'user-template-list__link--shared'
    )
    expect(wrapper.find('.user-template-private-link__url-box').exists()).toBe(
      true
    )
  })

  test('replaces a row in place', async () => {
    mockPages(
      page([
        userTemplate(1, 'Sprint Tracker', 'public'),
        userTemplate(2, 'Launch Plan', 'public'),
      ])
    )
    const wrapper = await mountComponent()

    wrapper.vm.replace(userTemplate(2, 'Launch Plan', 'private'))
    await flushPromises()

    expect(rowNames(wrapper)).toStrictEqual(['Sprint Tracker', 'Launch Plan'])
    expect(
      wrapper.findAll('.badge').map((badge) => badge.text())
    ).toStrictEqual([
      'userTemplateList.statePublic',
      'userTemplateList.statePrivate',
    ])
    expect(wrapper.find('.user-template-list__state-icon').classes()).toContain(
      'baserow-icon-eye'
    )
  })

  test('drops only the removed template without loading again', async () => {
    mockPages(
      page(
        [
          userTemplate(1, 'Sprint Tracker'),
          userTemplate(2, 'Growth Playbook'),
          userTemplate(3, 'Launch Plan'),
        ],
        3
      ),
      // Only recorded when the list is loaded again.
      page([userTemplate(1, 'Sprint Tracker')], 1)
    )
    const wrapper = await mountComponent()

    wrapper.vm.remove(2)
    await flushPromises()

    expect(requests).toHaveLength(1)
    expect(rowNames(wrapper)).toStrictEqual(['Sprint Tracker', 'Launch Plan'])
    expect(wrapper.find('.user-template-list__title').text()).toBe(
      'userTemplateList.count - 2'
    )
  })

  test('reloads the first page when the removed template is not loaded', async () => {
    mockPages(
      page(
        [userTemplate(1, 'Sprint Tracker'), userTemplate(2, 'Growth Playbook')],
        25
      ),
      page([userTemplate(1, 'Sprint Tracker')], 24)
    )
    const wrapper = await mountComponent()

    // For example a template of a later page that is no longer loaded.
    wrapper.vm.remove(25)
    await flushPromises()

    expect(requests).toStrictEqual([
      { offset: 0, limit: 20 },
      { offset: 0, limit: 20 },
    ])
    expect(rowNames(wrapper)).toStrictEqual(['Sprint Tracker'])
    expect(wrapper.find('.user-template-list__title').text()).toBe(
      'userTemplateList.count - 24'
    )
  })

  describe('when a template is removed while a page loads', () => {
    const templates = Array.from({ length: 22 }, (_, i) =>
      userTemplate(i + 1, `Template ${i + 1}`)
    )
    const remaining = templates.filter(({ id }) => id !== 5)

    const removeWhileLoading = async (...reloads) => {
      const nextPage = heldBack()
      mockPages(page(templates.slice(0, 20), 22), nextPage.reply, ...reloads)
      const wrapper = await mountComponent()

      wrapper.findComponent(InfiniteScroll).vm.$emit('load-next-page', 2)
      await flushPromises()
      wrapper.vm.remove(5)
      await flushPromises()
      return { wrapper, nextPage }
    }

    test('drops it at once and pages on from the reloaded first page', async () => {
      const reload = heldBack()
      const { wrapper, nextPage } = await removeWhileLoading(
        reload.reply,
        page(remaining.slice(20), 21)
      )

      expect(rowNames(wrapper)).not.toContain('Template 5')
      expect(wrapper.find('.user-template-list__title').text()).toBe(
        'userTemplateList.count - 21'
      )

      // The next page was asked for before the delete, but the server answers
      // after it, so template 21 moved to the first page.
      nextPage.send([200, page(remaining.slice(20), 21)])
      reload.send([200, page(remaining.slice(0, 20), 21)])
      await flushPromises()

      expect(requests).toStrictEqual([
        { offset: 0, limit: 20 },
        { offset: 20, limit: 20 },
        { offset: 0, limit: 20 },
      ])
      expect(rowNames(wrapper)).toStrictEqual(
        remaining.slice(0, 20).map(({ name }) => name)
      )

      wrapper.findComponent(InfiniteScroll).vm.$emit('load-next-page', 2)
      await flushPromises()

      expect(requests[3]).toStrictEqual({ offset: 20, limit: 20 })
      expect(rowNames(wrapper)).toStrictEqual(remaining.map(({ name }) => name))
      expect(wrapper.find('.user-template-list__title').text()).toBe(
        'userTemplateList.count - 21'
      )
    })

    test('shows the error when the reload fails, and loads again on retry', async () => {
      const { wrapper, nextPage } = await removeWhileLoading(
        () => [500, {}],
        page(remaining.slice(0, 20), 21)
      )
      nextPage.send([200, page(remaining.slice(20), 21)])
      await flushPromises()

      expect(wrapper.find('.template-empty-state__title').text()).toBe(
        'userTemplateList.errorTitle'
      )

      await wrapper.find('.template-empty-state .button').trigger('click')
      await flushPromises()

      expect(requests).toStrictEqual([
        { offset: 0, limit: 20 },
        { offset: 20, limit: 20 },
        { offset: 0, limit: 20 },
        { offset: 0, limit: 20 },
      ])
      expect(rowNames(wrapper)).toStrictEqual(
        remaining.slice(0, 20).map(({ name }) => name)
      )
    })

    test('reloads the first page when a page loaded after the deletion was asked for', async () => {
      mockPages(
        page(templates.slice(0, 20), 22),
        // Answered after the server deleted template 5, but before the client
        // got the answer to the delete.
        page(remaining.slice(20), 21),
        page(remaining.slice(0, 20), 21),
        page(remaining.slice(20), 21)
      )
      const wrapper = await mountComponent()

      const requestedAt = performance.now()
      wrapper.findComponent(InfiniteScroll).vm.$emit('load-next-page', 2)
      await flushPromises()
      wrapper.vm.remove(5, requestedAt)
      await flushPromises()

      expect(requests).toStrictEqual([
        { offset: 0, limit: 20 },
        { offset: 20, limit: 20 },
        { offset: 0, limit: 20 },
      ])
      expect(rowNames(wrapper)).toStrictEqual(
        remaining.slice(0, 20).map(({ name }) => name)
      )

      wrapper.findComponent(InfiniteScroll).vm.$emit('load-next-page', 2)
      await flushPromises()

      expect(rowNames(wrapper)).toStrictEqual(remaining.map(({ name }) => name))
      expect(wrapper.find('.user-template-list__title').text()).toBe(
        'userTemplateList.count - 21'
      )
    })
  })

  test('shows the empty state when the last template is removed', async () => {
    mockPages(page([userTemplate(1, 'Sprint Tracker')]))
    const wrapper = await mountComponent()

    wrapper.vm.remove(1)
    await flushPromises()

    expect(wrapper.find('.template-empty-state__title').text()).toBe(
      'userTemplateList.emptyTitle'
    )
  })

  describe('delete only', () => {
    test.each([
      ['private', ['userTemplateList.download', 'userTemplateList.delete']],
      ['public', ['userTemplateList.download', 'userTemplateList.delete']],
      ['blocked', ['userTemplateList.delete']],
    ])(
      'tells that user templates are off and only downloads or deletes a %s one',
      async (state, actions) => {
        const template = userTemplate(1, 'Sprint Tracker', state, {
          private_link_token: 'token',
          can_make_public: true,
        })
        mockPages(page([template]))
        const wrapper = await mountComponent({ deleteOnly: true })

        expect(wrapper.find('.alert').text()).toBe('userTemplateList.turnedOff')
        expect(wrapper.text()).not.toContain('userTemplateList.newTemplate')
        expect(wrapper.find('.user-template-list__link').exists()).toBe(false)

        const row = wrapper.find(
          '.user-template-list__row:not(.user-template-list__row--head)'
        )
        await row.trigger('click')
        await row
          .find('.user-template-list__name')
          .trigger('keydown', { key: 'Enter' })
        expect(row.find('[role="button"]').exists()).toBe(false)

        await wrapper.find('.user-template-list__more').trigger('click')
        const links = wrapper.findAll('.context__menu-item-link')
        expect(links.map((link) => link.text())).toStrictEqual(actions)
        expect(wrapper.find('.context__menu-item').classes()).not.toContain(
          'context__menu-item--with-separator'
        )

        await links.at(-1).trigger('click')

        expect(wrapper.emitted('delete')).toStrictEqual([[template]])
        expect(wrapper.emitted('selected')).toBeUndefined()
      }
    )

    test('offers no new template once the last one is deleted', async () => {
      mockPages(page([]))
      const wrapper = await mountComponent({ deleteOnly: true })

      expect(wrapper.find('.alert').text()).toBe('userTemplateList.turnedOff')
      expect(wrapper.find('.template-empty-state__title').text()).toBe(
        'userTemplateList.emptyTitle'
      )
      expect(wrapper.find('.template-empty-state .button').exists()).toBe(false)
      expect(wrapper.text()).not.toContain('userTemplateList.emptyDescription')
    })
  })

  test('reloads the first page on refresh', async () => {
    mockPages(
      page([userTemplate(1, 'Sprint Tracker')]),
      page([userTemplate(2, 'New One'), userTemplate(1, 'Sprint Tracker')])
    )
    const wrapper = await mountComponent()

    await wrapper.vm.refresh()
    await flushPromises()

    expect(requests).toStrictEqual([
      { offset: 0, limit: 20 },
      { offset: 0, limit: 20 },
    ])
    expect(rowNames(wrapper)).toStrictEqual(['New One', 'Sprint Tracker'])
  })
})
