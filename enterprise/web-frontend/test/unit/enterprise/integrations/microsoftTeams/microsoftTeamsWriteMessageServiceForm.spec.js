import { defineComponent, reactive } from 'vue'
import { vi } from 'vitest'
import flushPromises from 'flush-promises'

import { TestApp } from '@baserow/test/helpers/testApp'
import AutomationBuilderFormulaInput from '@baserow/modules/automation/components/AutomationBuilderFormulaInput'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import FormulaInputField from '@baserow/modules/core/components/formula/FormulaInputField'
import MicrosoftTeamsWriteMessageServiceForm from '@baserow_enterprise/integrations/microsoftTeams/components/services/MicrosoftTeamsWriteMessageServiceForm'
import { OAuthSignInError } from '@baserow/modules/integrations/oauthAccount/composables/useOAuthSignIn'
import { OAUTH_ERROR_CODE } from '@baserow/modules/integrations/oauthAccount/constants'

const TEAMS_SCOPES = [
  'User.Read',
  'ChannelMessage.Send',
  'ChatMessage.Send',
  'Team.ReadBasic.All',
  'Channel.ReadBasic.All',
  'Chat.ReadBasic',
]

const IntegrationDropdownStub = defineComponent({
  name: 'IntegrationDropdown',
  props: {
    modelValue: { type: Number, default: null },
    serviceTypes: { type: Array, default: () => [] },
  },
  template: '<div class="integration-dropdown-stub" />',
})

const integration = (extra = {}) => ({
  id: 7,
  type: 'microsoft',
  name: 'Microsoft',
  connected: true,
  account_email: 'alice@contoso.com',
  account_name: 'Alice',
  account_type: 'work_or_school',
  scopes: TEAMS_SCOPES,
  ...extra,
})

const rawId = (id) => ({ formula: id, mode: 'raw' })

describe('Microsoft Teams write message service form', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  async function mountForm(
    defaultValues = {},
    integrationValues = {},
    otherIntegrations = []
  ) {
    // Reactive, like the store's applications.
    const application = reactive({
      id: 3,
      workspace: { id: 1 },
      integrations: [integration(integrationValues), ...otherIntegrations],
    })
    const wrapper = await testApp.mount(MicrosoftTeamsWriteMessageServiceForm, {
      props: {
        application,
        defaultValues: {
          integration_id: 7,
          required_scopes: TEAMS_SCOPES,
          ...defaultValues,
        },
      },
      global: {
        provide: {
          formulaComponent: AutomationBuilderFormulaInput,
          dataProvidersAllowed: [],
          applicationContext: {},
        },
        stubs: {
          Teleport: false,
          IntegrationDropdown: IntegrationDropdownStub,
        },
      },
    })
    await flushPromises()
    return wrapper
  }

  function destination(wrapper, field) {
    return wrapper.findAllComponents(InjectedFormulaInput)[
      field === 'channel_id' ? 1 : 0
    ]
  }

  function pick(wrapper, field, id) {
    destination(wrapper, field)
      .findComponent({ name: 'Dropdown' })
      .vm.$emit('input', id)
  }

  async function toggle(wrapper, field) {
    const input = destination(wrapper, field)
    const formula = input.findComponent(FormulaInputField)
    const needsConfirmation =
      formula.props('mode') !== 'raw' && formula.props('value')
    await input.findComponent({ name: 'ButtonText' }).trigger('click')
    if (needsConfirmation && formula.props('mode') !== 'raw') {
      await formula
        .findComponent({ name: 'FormulaInputModeChangeModal' })
        .findAllComponents({ name: 'Button' })[1]
        .trigger('click')
    }
    await flushPromises()
  }

  test('asks for the Teams permissions when the integration is created', async () => {
    testApp.mock.onGet(/microsoft-teams\/7\/teams\//).reply(200, [])
    const wrapper = await mountForm()

    expect(
      wrapper.findComponent(IntegrationDropdownStub).props('serviceTypes')
    ).toEqual(['microsoft_teams_write_message'])
    expect(wrapper.text()).toContain('microsoftTeamsForm.sentAs')
  })

  test('picks a team, then one of its channels', async () => {
    testApp.mock.onGet('/integrations/microsoft-teams/7/teams/').reply(200, [
      { id: 't1', name: 'Marketing' },
      { id: 't2', name: 'Sales' },
    ])
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/t1/channels/')
      .reply(200, [
        { id: '19:general@thread.tacv2', name: 'General', membership_type: '' },
      ])
    const wrapper = await mountForm()

    expect(wrapper.vm.teams.items.map(({ name }) => name)).toEqual([
      'Marketing',
      'Sales',
    ])
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(1)

    pick(wrapper, 'team_id', 't1')
    await flushPromises()
    pick(wrapper, 'channel_id', '19:general@thread.tacv2')

    expect(wrapper.vm.values.team_id).toEqual(rawId('t1'))
    expect(wrapper.vm.values.channel_id).toEqual(
      rawId('19:general@thread.tacv2')
    )
    expect(wrapper.vm.values.destination_label).toBe('General · Marketing')
    // Only the message is a formula input: the team and channel are lists.
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(1)
  })

  test('switching a fixed team ID to formula mode keeps the channel picker', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [{ id: 't1', name: 'Marketing' }])
    testApp.mock
      .onGet(/channels\/$/)
      .reply(200, [{ id: 'c1', name: 'General' }])
    const wrapper = await mountForm({
      team_id: rawId('t1'),
      channel_id: rawId('c1'),
    })

    await toggle(wrapper, 'team_id')

    expect(wrapper.vm.values.team_id).toEqual({
      formula: "'t1'",
      mode: 'simple',
    })
    expect(wrapper.vm.values.channel_id).toEqual(rawId('c1'))
    expect(
      destination(wrapper, 'channel_id')
        .findComponent({ name: 'Dropdown' })
        .exists()
    ).toBe(true)
    expect(destination(wrapper, 'channel_id').text()).toContain('General')
    expect(destination(wrapper, 'channel_id').text()).toContain(
      'microsoftTeamsForm.useFormula'
    )
    expect(wrapper.vm.teams.items).toEqual([{ id: 't1', name: 'Marketing' }])
  })

  test('a fixed team formula waits for the team name before picking a channel', async () => {
    let resolveTeams
    testApp.mock.onGet(/teams\/$/).reply(
      () =>
        new Promise((resolve) => {
          resolveTeams = resolve
        })
    )
    testApp.mock
      .onGet(/channels\/$/)
      .reply(200, [{ id: 'c1', name: 'General' }])
    const wrapper = await mountForm({
      team_id: { formula: "'t1'", mode: 'simple' },
    })
    const channel = destination(wrapper, 'channel_id').findComponent({
      name: 'Dropdown',
    })
    expect(channel.props('disabled')).toBe(true)
    resolveTeams([200, [{ id: 't1', name: 'Marketing' }]])
    await flushPromises()

    expect(channel.props('disabled')).toBe(false)
    pick(wrapper, 'channel_id', 'c1')
    expect(wrapper.vm.values.destination_label).toBe('General · Marketing')
  })

  test('a team mode round trip preserves both IDs and the destination label', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [{ id: 't1', name: 'Marketing' }])
    testApp.mock
      .onGet(/channels\/$/)
      .reply(200, [{ id: 'c1', name: 'General' }])
    const wrapper = await mountForm({
      team_id: rawId('t1'),
      channel_id: rawId('c1'),
      destination_label: 'General · Marketing',
    })

    await toggle(wrapper, 'team_id')
    await toggle(wrapper, 'team_id')

    expect(wrapper.vm.values.team_id).toEqual(rawId('t1'))
    expect(wrapper.vm.values.channel_id).toEqual(rawId('c1'))
    expect(wrapper.vm.values.destination_label).toBe('General · Marketing')
    expect(
      destination(wrapper, 'channel_id')
        .findComponent({ name: 'Dropdown' })
        .exists()
    ).toBe(true)
  })

  test('selecting another team clears the channel without changing its formula mode', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [
      { id: 't1', name: 'Marketing' },
      { id: 't2', name: 'Sales' },
    ])
    const wrapper = await mountForm({
      team_id: rawId('t1'),
      channel_id: { formula: "get('previous_node.1.channel')", mode: 'simple' },
    })

    pick(wrapper, 'team_id', 't2')
    await flushPromises()

    expect(wrapper.vm.values.channel_id).toEqual({
      formula: '',
      mode: 'simple',
    })
    expect(
      destination(wrapper, 'channel_id')
        .find('.formula-input-field__editor')
        .exists()
    ).toBe(true)
  })

  test('a dynamic team keeps the raw channel ID visible and editable', async () => {
    const wrapper = await mountForm({
      team_id: { formula: "get('previous_node.1.team')", mode: 'simple' },
      channel_id: rawId('c1'),
    })
    const channel = destination(wrapper, 'channel_id')
    const input = channel.find('.form-input__input')

    expect(channel.findComponent({ name: 'Dropdown' }).exists()).toBe(false)
    expect(input.element.value).toBe('c1')
    expect(wrapper.text()).toContain(
      'microsoftTeamsForm.dynamicTeamChannelHelp'
    )
    await input.setValue('c2')
    await flushPromises()
    expect(wrapper.emitted('values-changed').at(-1)[0].channel_id).toEqual(
      rawId('c2')
    )
    expect(testApp.mock.history.get).toHaveLength(0)

    await toggle(wrapper, 'channel_id')
    expect(channel.find('.formula-input-field__editor').exists()).toBe(true)
    expect(channel.text()).toContain('microsoftTeamsForm.useId')
    expect(wrapper.text()).not.toContain(
      'microsoftTeamsForm.dynamicTeamChannelHelp'
    )
    await toggle(wrapper, 'channel_id')
    expect(channel.find('.form-input__input').element.value).toBe('c2')
    expect(wrapper.text()).toContain(
      'microsoftTeamsForm.dynamicTeamChannelHelp'
    )
  })

  test('an empty team disables the channel list without changing the channel mode', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [{ id: 't1', name: 'Marketing' }])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const wrapper = await mountForm({
      team_id: { formula: "get('previous_node.1.team')", mode: 'simple' },
      channel_id: rawId('c1'),
    })
    await toggle(wrapper, 'team_id')

    const channel = destination(wrapper, 'channel_id')
    const list = channel.findComponent({ name: 'Dropdown' })
    expect(list.exists()).toBe(true)
    expect(list.props('disabled')).toBe(true)
    expect(list.props('placeholder')).toBe('microsoftTeamsForm.chooseTeamFirst')
    expect(channel.find('.formula-input-field__editor').exists()).toBe(false)
    expect(wrapper.vm.values.channel_id).toEqual(rawId('c1'))
    expect(channel.text()).toContain('microsoftTeamsForm.useFormula')

    await toggle(wrapper, 'channel_id')
    expect(channel.find('.formula-input-field__editor').exists()).toBe(true)
    expect(channel.text()).toContain('microsoftTeamsForm.pickFromList')
    await toggle(wrapper, 'channel_id')
    expect(channel.findComponent({ name: 'Dropdown' }).props('disabled')).toBe(
      true
    )
  })

  test('editing a manual team ID preserves the channel ID', async () => {
    const wrapper = await mountForm(
      {
        team_id: rawId('abc'),
        channel_id: rawId('c1'),
        destination_label: 'General · Marketing',
      },
      { scopes: ['User.Read'] }
    )
    const teamInput = destination(wrapper, 'team_id').find('.form-input__input')

    for (const id of ['abcd', 'abcde']) {
      await teamInput.setValue(id)
      await flushPromises()
      const values = wrapper.emitted('values-changed').at(-1)[0]
      expect(values.team_id).toEqual(rawId(id))
      expect(values.channel_id).toEqual(rawId('c1'))
      expect(values.destination_label).toBe('')
      expect(
        destination(wrapper, 'channel_id').find('.form-input__input').element
          .value
      ).toBe('c1')
    }
  })

  test('editing a fixed team formula preserves the channel ID', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [{ id: 't1', name: 'Marketing' }])
    testApp.mock
      .onGet(/channels\/$/)
      .reply(200, [{ id: 'c1', name: 'General' }])
    const wrapper = await mountForm({
      team_id: rawId('t1'),
      channel_id: rawId('c1'),
    })
    await toggle(wrapper, 'team_id')

    destination(wrapper, 'team_id')
      .findComponent(FormulaInputField)
      .vm.$emit('input', "'t2'")
    await flushPromises()

    const values = wrapper.emitted('values-changed').at(-1)[0]
    expect(values.team_id).toEqual({ formula: "'t2'", mode: 'simple' })
    expect(values.channel_id).toEqual(rawId('c1'))
    expect(
      destination(wrapper, 'channel_id')
        .findComponent({ name: 'Dropdown' })
        .props('value')
    ).toBe('c1')
  })

  test('picking another team clears the channel', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [{ id: 't1', name: 'A' }])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const wrapper = await mountForm({
      team_id: rawId('t1'),
      channel_id: rawId('c1'),
      destination_label: 'General · A',
    })

    pick(wrapper, 'team_id', 't2')

    expect(wrapper.vm.values.channel_id.formula).toBe('')
    expect(wrapper.vm.values.destination_label).toBe('')
  })

  test('switches to a chat and picks one', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [])
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/chats/')
      .reply(200, [{ id: 'c1', name: 'Bob', chat_type: 'oneOnOne' }])
    const wrapper = await mountForm()

    wrapper.vm.selectDestinationType(1)
    await flushPromises()
    pick(wrapper, 'chat_id', 'c1')

    expect(wrapper.vm.values.destination_type).toBe('chat')
    expect(wrapper.vm.values.chat_id).toEqual(rawId('c1'))
    expect(wrapper.vm.values.destination_label).toBe('Bob')
  })

  test('reopens a manual chat ID in formula mode even outside the chat list', async () => {
    testApp.mock.onGet(/chats\/$/).reply(200, [])
    const wrapper = await mountForm({
      destination_type: 'chat',
      chat_id: { formula: "'chat-1'", mode: 'simple' },
    })

    const chat = destination(wrapper, 'chat_id')
    expect(chat.findComponent(FormulaInputField).props('value')).toBe(
      "'chat-1'"
    )
    expect(chat.find('.formula-input-field__editor').exists()).toBe(true)
    expect(testApp.mock.history.get).toHaveLength(0)
    expect(wrapper.text()).toContain('microsoftTeamsForm.pickFromList')
    await toggle(wrapper, 'chat_id')
    expect(wrapper.vm.values.chat_id).toEqual(rawId('chat-1'))
  })

  test('keeps a formula until switching back to the picker is confirmed', async () => {
    testApp.mock.onGet(/chats\/$/).reply(200, [])
    const value = { formula: "get('previous_node.1.chat')", mode: 'simple' }
    const wrapper = await mountForm({
      destination_type: 'chat',
      chat_id: value,
    })
    const input = destination(wrapper, 'chat_id')

    await input.findComponent({ name: 'ButtonText' }).trigger('click')
    expect(wrapper.vm.values.chat_id).toEqual(value)
    expect(testApp.mock.history.get).toHaveLength(0)

    await input
      .findComponent({ name: 'FormulaInputModeChangeModal' })
      .findAllComponents({ name: 'Button' })[1]
      .trigger('click')
    await flushPromises()
    expect(wrapper.vm.values.chat_id).toEqual(rawId(''))
    expect(testApp.mock.history.get).toHaveLength(1)
  })

  test('a destination can be an id or a formula', async () => {
    testApp.mock.onGet(/chats\/$/).reply(200, [])
    const wrapper = await mountForm({ destination_type: 'chat' })
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(1)

    await toggle(wrapper, 'chat_id')
    await flushPromises()

    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(2)
    expect(wrapper.text()).toContain('microsoftTeamsForm.pickFromList')
  })

  test('offers the formula switch once an account is chosen', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [])
    const wrapper = await mountForm({ integration_id: null })
    expect(wrapper.text()).not.toContain('microsoftTeamsForm.useFormula')

    wrapper
      .findComponent(IntegrationDropdownStub)
      .vm.$emit('update:modelValue', 7)
    await flushPromises()

    expect(wrapper.text()).toContain('microsoftTeamsForm.useFormula')
  })

  test('a destination from data stays a formula', async () => {
    const wrapper = await mountForm({
      destination_type: 'chat',
      chat_id: { formula: "get('data_source.Chats.0.id')", mode: 'simple' },
    })

    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(2)
    expect(testApp.mock.history.get).toHaveLength(0)
  })

  test('a chat switched back from a formula to the list loads the chats', async () => {
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/chats/')
      .reply(200, [{ id: 'chat1', name: 'Bob', chat_type: 'oneOnOne' }])
    const wrapper = await mountForm({
      destination_type: 'chat',
      chat_id: { formula: "get('data_source.Chats.0.id')", mode: 'simple' },
    })
    expect(testApp.mock.history.get).toHaveLength(0)

    await toggle(wrapper, 'chat_id')
    await flushPromises()

    expect(testApp.mock.history.get).toHaveLength(1)
    expect(wrapper.vm.chats.items.map(({ id }) => id)).toEqual(['chat1'])
  })

  test('a team switched back from a formula to the list loads the teams', async () => {
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/')
      .reply(200, [{ id: 't1', name: 'A' }])
    const wrapper = await mountForm({
      team_id: { formula: "get('previous_node.1.team')", mode: 'simple' },
    })
    expect(testApp.mock.history.get).toHaveLength(0)

    await toggle(wrapper, 'team_id')
    await flushPromises()

    expect(testApp.mock.history.get.map(({ url }) => url)).toEqual([
      '/integrations/microsoft-teams/7/teams/',
    ])
    expect(wrapper.vm.teams.items.map(({ id }) => id)).toEqual(['t1'])
  })

  test('a channel switched back from a formula to the list loads the channels', async () => {
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/')
      .reply(200, [{ id: 't1', name: 'A' }])
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/t1/channels/')
      .reply(200, [{ id: 'c1', name: 'General', membership_type: '' }])
    const wrapper = await mountForm({
      team_id: rawId('t1'),
      channel_id: { formula: "get('previous_node.1.channel')", mode: 'simple' },
    })
    expect(testApp.mock.history.get.map(({ url }) => url)).not.toContain(
      '/integrations/microsoft-teams/7/teams/t1/channels/'
    )

    await toggle(wrapper, 'channel_id')
    await flushPromises()

    expect(wrapper.vm.channels.items.map(({ id }) => id)).toEqual(['c1'])
  })

  test('a slower answer for an earlier team does not replace the list', async () => {
    const later = (ms, data) => () =>
      new Promise((resolve) => setTimeout(() => resolve([200, data]), ms))
    testApp.mock.onGet('/integrations/microsoft-teams/7/teams/').reply(200, [
      { id: 'tA', name: 'A' },
      { id: 'tB', name: 'B' },
    ])
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/tA/channels/')
      .reply(later(80, [{ id: 'cA', name: 'Channel of A' }]))
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/tB/channels/')
      .reply(later(10, [{ id: 'cB', name: 'Channel of B' }]))
    const wrapper = await mountForm()

    pick(wrapper, 'team_id', 'tA')
    // Team A's channels are asked for, and answer last.
    await flushPromises()
    expect(testApp.mock.history.get.map(({ url }) => url)).toContain(
      '/integrations/microsoft-teams/7/teams/tA/channels/'
    )
    pick(wrapper, 'team_id', 'tB')
    await new Promise((resolve) => setTimeout(resolve, 150))
    await flushPromises()

    expect(wrapper.vm.channels.items.map(({ id }) => id)).toEqual(['cB'])
    expect(wrapper.vm.channels.loading).toBe(false)
  })

  test('switching account while a list loads shows the new account lists', async () => {
    let answerOldTeams = null
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/')
      .reply(
        () =>
          new Promise(
            (resolve) =>
              (answerOldTeams = () =>
                resolve([200, [{ id: 'team-of-7', name: 'Old' }]]))
          )
      )
    testApp.mock
      .onGet('/integrations/microsoft-teams/8/teams/')
      .reply(200, [{ id: 'team-of-8', name: 'New' }])
    const wrapper = await mountForm({}, {}, [
      integration({ id: 8, account_email: 'bob@contoso.com' }),
    ])
    expect(wrapper.vm.teams.loading).toBe(true)

    wrapper
      .findComponent(IntegrationDropdownStub)
      .vm.$emit('update:modelValue', 8)
    await flushPromises()
    // The old account's teams answer only now.
    answerOldTeams()
    await flushPromises()

    expect(wrapper.vm.teams.items.map(({ id }) => id)).toEqual(['team-of-8'])
    expect(wrapper.vm.teams.loading).toBe(false)
  })

  test('picking a team loads its channels without listing the teams again', async () => {
    testApp.mock
      .onGet('/integrations/microsoft-teams/7/teams/')
      .reply(200, [{ id: 't1', name: 'A' }])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const wrapper = await mountForm()

    pick(wrapper, 'team_id', 't1')
    await flushPromises()

    expect(testApp.mock.history.get.map(({ url }) => url)).toEqual([
      '/integrations/microsoft-teams/7/teams/',
      '/integrations/microsoft-teams/7/teams/t1/channels/',
    ])
  })

  test('switching account clears what was picked from the other account', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const wrapper = await mountForm(
      {
        team_id: rawId('t1'),
        channel_id: rawId('c1'),
        destination_label: 'General · A',
      },
      {},
      [integration({ id: 8 })]
    )

    wrapper
      .findComponent(IntegrationDropdownStub)
      .vm.$emit('update:modelValue', 8)
    await flushPromises()

    expect(wrapper.vm.values.integration_id).toBe(8)
    expect(wrapper.vm.values.team_id.formula).toBe('')
    expect(wrapper.vm.values.channel_id.formula).toBe('')
    expect(wrapper.vm.values.destination_label).toBe('')
  })

  test('switching account keeps a destination from data', async () => {
    testApp.mock.onGet(/chats\/$/).reply(200, [])
    const formula = { formula: "get('data_source.Chats.0.id')", mode: 'simple' }
    const wrapper = await mountForm(
      { destination_type: 'chat', chat_id: formula },
      {},
      [integration({ id: 8 })]
    )

    wrapper
      .findComponent(IntegrationDropdownStub)
      .vm.$emit('update:modelValue', 8)
    await flushPromises()

    expect(wrapper.vm.values.chat_id).toEqual(formula)
  })

  test('choosing a first account keeps the ids entered before', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const wrapper = await mountForm({
      integration_id: null,
      team_id: rawId('t1'),
      channel_id: rawId('c1'),
    })

    wrapper
      .findComponent(IntegrationDropdownStub)
      .vm.$emit('update:modelValue', 7)
    await flushPromises()

    expect(wrapper.vm.values.team_id).toEqual(rawId('t1'))
    expect(wrapper.vm.values.channel_id).toEqual(rawId('c1'))
  })

  test('an undo restoring another account keeps its destination', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const wrapper = await mountForm({ team_id: rawId('t1') }, {}, [
      integration({ id: 8 }),
    ])

    await wrapper.setProps({
      defaultValues: {
        integration_id: 8,
        team_id: rawId('t2'),
        channel_id: rawId('c2'),
      },
    })
    await wrapper.vm.reset(true)
    await flushPromises()

    expect(wrapper.vm.values.integration_id).toBe(8)
    expect(wrapper.vm.values.team_id).toEqual(rawId('t2'))
    expect(wrapper.vm.values.channel_id).toEqual(rawId('c2'))
  })

  test('a formula restored by undo is shown as a formula', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [{ id: 't1', name: 'A' }])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const wrapper = await mountForm({ team_id: rawId('t1') })
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(1)

    await wrapper.setProps({
      defaultValues: {
        integration_id: 7,
        team_id: { formula: "get('previous_node.1.team')", mode: 'simple' },
      },
    })
    await wrapper.vm.reset(true)
    await flushPromises()

    // The restored team and the message use the formula editor.
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(2)
  })

  test('a formula restored after picking from the list is shown as a formula', async () => {
    testApp.mock.onGet(/teams\/$/).reply(200, [{ id: 't1', name: 'A' }])
    testApp.mock.onGet(/channels\/$/).reply(200, [])
    const formula = { formula: "get('previous_node.1.team')", mode: 'simple' }
    const wrapper = await mountForm({ team_id: formula })
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(2)

    // Back to the list, which clears the team.
    await toggle(wrapper, 'team_id')
    await flushPromises()
    expect(wrapper.vm.isFormula('team_id')).toBe(false)

    // Then an undo, or someone else's change, brings the formula back.
    await wrapper.setProps({
      defaultValues: { integration_id: 7, team_id: formula },
    })
    await wrapper.vm.reset(true)
    await flushPromises()

    expect(wrapper.vm.isFormula('team_id')).toBe(true)
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(2)
  })

  test('asks to grant access when the Teams permissions are missing', async () => {
    const wrapper = await mountForm({}, { scopes: ['User.Read'] })

    expect(wrapper.text()).toContain('microsoftTeamsForm.grantAccess')
    // Without the permissions there's nothing to list.
    expect(testApp.mock.history.get).toHaveLength(0)
    expect(wrapper.findAll('.formula-input-field__editor')).toHaveLength(1)
  })

  test('lists again once access is granted', async () => {
    testApp.mock.onGet('/integrations/microsoft-teams/7/teams/').reply(200, [])
    const wrapper = await mountForm({}, { scopes: ['User.Read'] })
    const popup = { close: vi.fn() }
    const open = vi.spyOn(window, 'open').mockReturnValue(popup)
    // Like the real sign-in, it stores the integration with what was granted.
    const signIn = vi.fn().mockImplementation(async ({ application }) => {
      await testApp.store.dispatch('integration/forceUpdate', {
        application,
        integration: application.integrations[0],
        values: { scopes: TEAMS_SCOPES },
      })
      return { created: false }
    })
    wrapper.vm.oauth.signIn = signIn

    await wrapper.vm.grantAccess()
    await flushPromises()
    open.mockRestore()

    expect(signIn).toHaveBeenCalledWith(
      expect.objectContaining({
        popup,
        serviceTypes: ['microsoft_teams_write_message'],
      })
    )
    expect(wrapper.text()).not.toContain('microsoftTeamsForm.grantAccess')
    expect(testApp.mock.history.get).toHaveLength(1)
  })

  test('a reconnect can be cancelled when its sign-in window is gone', async () => {
    const wrapper = await mountForm({}, { connected: false })
    const open = vi.spyOn(window, 'open').mockReturnValue({ close: vi.fn() })
    // Like the real sign-in, it waits for the popup until it's given up on.
    wrapper.vm.oauth.signIn = ({ signal }) =>
      new Promise((resolve, reject) =>
        signal.addEventListener('abort', () =>
          reject(new OAuthSignInError(OAUTH_ERROR_CODE.SIGN_IN_CANCELLED))
        )
      )
    const reconnect = () =>
      wrapper
        .findAll('button')
        .find((button) => button.text() === 'microsoftTeamsForm.reconnect')

    await reconnect().trigger('click')
    await flushPromises()
    open.mockRestore()
    const cancel = wrapper
      .findAll('a, button')
      .find((element) => element.text() === 'action.cancel')
    expect(cancel).toBeDefined()

    await cancel.trigger('click')
    await flushPromises()

    expect(wrapper.vm.signingIn).toBe(false)
    expect(reconnect().attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).not.toContain('action.cancel')
    // Giving up isn't a failure to report.
    expect(wrapper.text()).not.toContain('oauthAccountErrors')
  })

  test('refuses a personal account', async () => {
    const wrapper = await mountForm({}, { account_type: 'personal' })

    expect(wrapper.text()).toContain('microsoftTeamsForm.personalAccount')
    expect(testApp.mock.history.get).toHaveLength(0)
  })

  test('shows why a list could not be loaded', async () => {
    testApp.dontFailOnErrorResponses()
    testApp.mock.onGet(/teams\/$/).reply(400, {
      error: 'ERROR_MICROSOFT_TEAMS_PICKER',
      detail: 'The connected Microsoft account must be connected again.',
    })
    const wrapper = await mountForm()

    expect(wrapper.vm.teams.error).toBe(
      'The connected Microsoft account must be connected again.'
    )
  })
})
