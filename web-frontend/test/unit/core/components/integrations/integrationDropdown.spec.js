import { TestApp } from '@baserow/test/helpers/testApp'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import IntegrationCreateEditModal from '@baserow/modules/core/components/integrations/IntegrationCreateEditModal'
import WorkspaceSettingsModal from '@baserow/modules/core/components/workspace/WorkspaceSettingsModal'
import { SlackBotIntegrationType } from '@baserow/modules/integrations/slack/integrationTypes'
import { flushPromises } from '@vue/test-utils'

const APPLICATION = {
  id: 100,
  name: 'Customers',
  type: 'database',
  integrations: [],
}
const SHARED_APPLICATION_ID = 99

// What the API returns: `application_id` tells the levels apart.
const own = (values) => ({
  can_associate: true,
  type: SlackBotIntegrationType.getType(),
  application_id: APPLICATION.id,
  ...values,
})
const ofWorkspace = (values) => ({
  type: SlackBotIntegrationType.getType(),
  application_id: SHARED_APPLICATION_ID,
  can_associate: true,
  ...values,
})

describe('IntegrationDropdown', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const mountDropdown = async (props = {}, options = {}) =>
    testApp.mount(IntegrationDropdown, {
      ...options,
      props: {
        application: APPLICATION,
        integrations: [],
        integrationType: testApp.store.$registry.get(
          'integration',
          SlackBotIntegrationType.getType()
        ),
        ...props,
      },
    })

  test('only a retained forbidden ID appears with a generic label', async () => {
    const wrapper = await mountDropdown({
      integrations: [
        ofWorkspace({ id: 12, name: 'Private canary', can_associate: false }),
      ],
      autoSelectFirst: true,
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()
    expect(wrapper.findComponent({ name: 'DropdownItem' }).exists()).toBe(false)
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    await wrapper.setProps({ modelValue: 12 })
    const item = wrapper.findComponent({ name: 'DropdownItem' })
    expect(item.props('name')).toBe('integrationDropdown.restricted')
    expect(wrapper.text()).not.toContain('Private canary')
    await wrapper.setProps({ integrations: [{ id: 12, can_associate: false }] })
    expect(wrapper.findComponent({ name: 'DropdownItem' }).props('name')).toBe(
      'integrationDropdown.restricted'
    )
  })

  test('creating an integration selects it through the v-model event', async () => {
    // A parent binds this with `v-model`, which in Vue 3 listens for
    // `update:modelValue` and nothing else. Emitting only `input` drops the
    // selection of the bot that was just created.
    const wrapper = await mountDropdown()
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    wrapper
      .findComponent(IntegrationCreateEditModal)
      .vm.$emit('created', { id: 7, name: 'Bot' })

    expect(wrapper.emitted('update:modelValue')).toEqual([[7]])
  })

  test('the only integration is selected through the v-model event too', async () => {
    const wrapper = await mountDropdown({ autoSelectFirst: true })

    await wrapper.setProps({
      integrations: [own({ id: 9, name: 'Only bot' })],
    })
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('update:modelValue')).toEqual([[9]])
  })

  test('the footer takes focus and answers the keyboard', async () => {
    // An anchor with no `href` is skipped by tab and answers no key, which
    // makes creating the first bot unreachable without a mouse.
    const wrapper = await mountDropdown()
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    const footer = wrapper.find('.select__footer-button')
    expect(footer.element.tagName).toBe('BUTTON')
    expect(footer.attributes('type')).toBe('button')
  })

  test('picking one from the list reaches the parent both ways', async () => {
    // Declaring `update:modelValue` keeps a parent's listener out of
    // `$attrs`, so it no longer falls through to the dropdown below. This
    // component has to re-emit it or the list stops selecting anything.
    const wrapper = await mountDropdown({
      integrations: [own({ id: 9, name: 'Bot' })],
    })

    wrapper.findComponent({ name: 'Dropdown' }).vm.$emit('input', 9)

    expect(wrapper.emitted('update:modelValue')).toEqual([[9]])
    expect(wrapper.emitted('input')).toEqual([[9]])
  })

  test('the only integration is not auto-selected over one already chosen', async () => {
    // The guard has to read what the parent bound, which under `v-model`
    // arrives as `modelValue` and never as `value`.
    const wrapper = await mountDropdown({
      autoSelectFirst: true,
      modelValue: 3,
    })

    await wrapper.setProps({ integrations: [own({ id: 9, name: 'Only bot' })] })
    await wrapper.vm.$nextTick()

    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  test('any own integration is edited from its row without choosing it', async () => {
    // An export strips the token, so an imported bot arrives named and
    // unusable. The pencil on its row is the quickest way to repair it.
    const wrapper = await mountDropdown({
      integrations: [
        own({ id: 9, name: 'Bot', token: '' }),
        own({ id: 10, name: 'Alerts', token: '' }),
      ],
      modelValue: 9,
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    const pencils = wrapper.findAll('.integration-dropdown__action')
    expect(pencils).toHaveLength(2)
    await pencils[1].trigger('click')
    await wrapper.vm.$nextTick()

    const modals = wrapper.findAllComponents(IntegrationCreateEditModal)
    const editing = modals.find((modal) => !modal.props('create'))
    expect(editing.props('integration')).toMatchObject({ id: 10 })
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  test('a host that is only looked at offers no edit', async () => {
    const wrapper = await mountDropdown({
      integrations: [own({ id: 9, name: 'Bot', token: '' })],
      modelValue: 9,
      allowEditing: false,
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    expect(wrapper.findAll('.integration-dropdown__action')).toHaveLength(0)
  })

  const sections = (wrapper) =>
    wrapper
      .findAllComponents({ name: 'DropdownSection' })
      .filter((section) => section.props('title'))
      .map((section) => [
        section.props('title'),
        section
          .findAllComponents({ name: 'DropdownItem' })
          .map((item) => item.props('name')),
      ])

  test('the workspace integrations are listed apart from the own ones', async () => {
    const wrapper = await mountDropdown({
      integrations: [
        own({ id: 9, name: 'Bot' }),
        ofWorkspace({ id: 12, name: 'Team bot' }),
        own({ id: 10, name: 'Alerts' }),
      ],
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    expect(sections(wrapper)).toEqual([
      ['Customers', ['Bot', 'Alerts']],
      ['integrationDropdown.workspaceIntegrations', ['Team bot']],
    ])
  })

  test('the list looks as before when the workspace has none', async () => {
    const wrapper = await mountDropdown({
      integrations: [
        own({ id: 9, name: 'Bot' }),
        own({ id: 10, name: 'Alerts' }),
      ],
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    expect(sections(wrapper)).toEqual([])
    expect(wrapper.find('.dropdown-section').exists()).toBe(false)
    expect(
      wrapper
        .findAllComponents({ name: 'DropdownItem' })
        .map((item) => item.props('name'))
    ).toEqual(['Bot', 'Alerts'])
  })

  test('adding sits in the own section once the workspace has some', async () => {
    // Below both sections, it would read as adding a workspace integration.
    const wrapper = await mountDropdown({
      integrations: [
        own({ id: 9, name: 'Bot' }),
        ofWorkspace({ id: 12, name: 'Team bot' }),
      ],
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    const [ownSection] = wrapper.findAllComponents({ name: 'DropdownSection' })
    expect(ownSection.find('.integration-dropdown__add').exists()).toBe(true)
    expect(wrapper.find('.select__footer').exists()).toBe(false)
  })

  test('the own section still shows, to add one, when the application has none', async () => {
    const wrapper = await mountDropdown({
      integrations: [ofWorkspace({ id: 12, name: 'Team bot' })],
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    expect(sections(wrapper)).toEqual([
      ['Customers', []],
      ['integrationDropdown.workspaceIntegrations', ['Team bot']],
    ])
    expect(wrapper.find('.integration-dropdown__add').exists()).toBe(true)
  })

  test('a workspace integration says who it runs as', async () => {
    // It acts the same in every application, so whoever picks it should know
    // whose access it uses.
    const wrapper = await mountDropdown({
      integrationType: testApp.store.$registry.get(
        'integration',
        'local_baserow'
      ),
      integrations: [
        own({ id: 9, name: 'Own data' }),
        ofWorkspace({
          id: 12,
          name: 'Team data',
          authorized_subject: {
            id: 1,
            type: 'auth.User',
            first_name: 'Ada',
            username: 'ada@example.com',
          },
        }),
      ],
    })
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    const descriptions = Object.fromEntries(
      wrapper
        .findAllComponents({ name: 'DropdownItem' })
        .map((item) => [item.props('name'), item.props('description')])
    )
    expect(descriptions).toEqual({
      'Own data': null,
      'Team data': 'localBaserowIntegrationType.localBaserowWorkspaceHint',
    })
  })

  const withWorkspace = (props = {}, options = {}) => {
    testApp.store.commit('workspace/ADD_ITEM', { id: 1, name: 'Workspace' })
    return mountDropdown(
      {
        application: { ...APPLICATION, workspace: { id: 1 } },
        integrations: [
          own({ id: 9, name: 'Bot', token: '' }),
          ofWorkspace({ id: 12, name: 'Team bot', token: '' }),
        ],
        modelValue: 12,
        ...props,
      },
      options
    )
  }

  test('a workspace integration links to the workspace settings', async () => {
    // Editing it changes it for every application, which is done from the
    // workspace settings, by an Admin.
    const wrapper = await withWorkspace()
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    const actions = wrapper.findAll('.integration-dropdown__action')
    expect(actions.map((action) => action.attributes('aria-label'))).toEqual([
      'integrationDropdown.editIntegration',
      'integrationDropdown.editInWorkspaceSettings',
    ])

    const settings = wrapper.findComponent(WorkspaceSettingsModal)
    const show = vi.spyOn(settings.vm, 'show').mockImplementation(() => {})
    await actions[1].trigger('click')

    expect(show).toHaveBeenCalledWith('integrations')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
    // Creating one still makes it the application's own.
    const modals = wrapper.findAllComponents(IntegrationCreateEditModal)
    expect(modals[0].props('application')).toMatchObject({ id: APPLICATION.id })
  })

  test('no link to the workspace settings for who may not open them', async () => {
    const wrapper = await withWorkspace(
      {},
      { global: { mocks: { $hasPermission: () => false } } }
    )
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    expect(
      wrapper
        .findAll('.integration-dropdown__action')
        .map((action) => action.attributes('aria-label'))
    ).toEqual(['integrationDropdown.editIntegration'])
    expect(wrapper.findComponent(WorkspaceSettingsModal).exists()).toBe(false)
  })

  test('Enter on a row action uses it rather than choosing the row', async () => {
    // The dropdown chooses the highlighted item on Enter, which would make a
    // focused pencil choose its integration instead of editing it.
    const wrapper = await withWorkspace()
    const dropdown = wrapper.findComponent({ name: 'Dropdown' })
    await dropdown.vm.show()
    await wrapper.vm.$nextTick()
    dropdown.vm.focusedDropdownItem = 9

    const pencil = wrapper.find('.integration-dropdown__action')
    const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })
    pencil.element.dispatchEvent(event)

    expect(event.defaultPrevented).toBe(false)
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()
  })

  test.each([
    ['the own section', '.integration-dropdown__add', ''],
    ['an empty search', '.integration-dropdown__empty-add', 'nothing like it'],
  ])('adding from %s opens the create modal', async (_, selector, query) => {
    const wrapper = await withWorkspace()
    const dropdown = wrapper.findComponent({ name: 'Dropdown' })
    await dropdown.vm.show()
    dropdown.vm.search(query)
    await wrapper.vm.$nextTick()

    const create = wrapper
      .findAllComponents(IntegrationCreateEditModal)
      .find((modal) => modal.props('create'))
    const show = vi.spyOn(create.vm, 'show').mockImplementation(() => {})
    await wrapper.find(selector).trigger('click')

    expect(show).toHaveBeenCalled()
  })

  test('adding stays at hand when a search hides even the "none" choice', async () => {
    // The footer is gone once the workspace has integrations, so the empty
    // state is the only place left to add one from.
    const wrapper = await withWorkspace({ noneLabel: 'No authentication' })
    const dropdown = wrapper.findComponent({ name: 'Dropdown' })
    await dropdown.vm.show()
    dropdown.vm.search('nothing like it')
    await wrapper.vm.$nextTick()

    const empty = wrapper.find('.select__items--empty')
    expect(empty.text()).toContain('dropdown.empty')
    expect(empty.text()).not.toContain('integrationDropdown.noIntegrations')
    expect(empty.find('.integration-dropdown__empty-add').exists()).toBe(true)
  })

  test('editing moves the focus into the modal and keeps it there', async () => {
    // Left on the pencil of the closed dropdown, the focus would send what's
    // typed to the form behind the modal. The modal has to really be moved
    // to the body, as in the app, or its focus would reopen the dropdown.
    const wrapper = await mountDropdown(
      { integrations: [own({ id: 9, name: 'Bot', token: '' })] },
      { global: { stubs: { Teleport: false } } }
    )
    await wrapper.findComponent({ name: 'Dropdown' }).vm.show()
    await wrapper.vm.$nextTick()

    const pencil = wrapper.find('.integration-dropdown__action')
    pencil.element.focus()
    await pencil.trigger('click')
    await flushPromises()

    const editing = wrapper
      .findAllComponents(IntegrationCreateEditModal)
      .find((modal) => !modal.props('create'))
    const element = editing.vm.getTeleportedElement()
    expect(element.contains(document.activeElement)).toBe(true)

    // Going back from the first field wraps round to the last.
    const back = new KeyboardEvent('keydown', {
      key: 'Tab',
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    })
    document.activeElement.dispatchEvent(back)
    expect(back.defaultPrevented).toBe(true)
    expect(element.contains(document.activeElement)).toBe(true)
  })
})

describe('IntegrationDropdown default priority', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([
    [[own({ id: 1 }), ofWorkspace({ id: 2 })], null, 1],
    [[ofWorkspace({ id: 2 })], null, 2],
    [[own({ id: 1 }), own({ id: 3 }), ofWorkspace({ id: 2 })], null, null],
    [[ofWorkspace({ id: 2 }), ofWorkspace({ id: 3 })], null, null],
    [[own({ id: 1 }), ofWorkspace({ id: 2 })], 2, null],
  ])(
    'selects only an unambiguous default (%j, selected %s)',
    async (integrations, modelValue, expected) => {
      const wrapper = await testApp.mount(IntegrationDropdown, {
        props: {
          application: { ...APPLICATION, type: 'builder' },
          integrationType: testApp.store.$registry.get(
            'integration',
            SlackBotIntegrationType.getType()
          ),
          integrations,
          modelValue,
          autoSelectFirst: true,
        },
      })
      expect(wrapper.emitted('update:modelValue')).toEqual(
        expected === null ? undefined : [[expected]]
      )
    }
  )
})
