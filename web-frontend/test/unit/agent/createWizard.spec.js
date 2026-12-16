import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import { clone } from '@baserow/modules/core/utils/object'
import AgentCreateModal from '@baserow/modules/agent/components/AgentCreateModal'
import AgentCreateReviewStep from '@baserow/modules/agent/components/AgentCreateReviewStep'
import { agentData, choose, page, workspace as workspaceData } from './helpers'

const tools = [
  { name: 'list_tables', group: 'database', changes_data: false },
  { name: 'create_rows', group: 'database', changes_data: true },
]

describe('AgentCreateModal', () => {
  let testApp, workspace, agentType

  beforeEach(async () => {
    testApp = new TestApp()
    await testApp.store.dispatch('workspace/forceCreate', {
      ...clone(workspaceData),
      ai_features: {
        ai_agent: { models: { openai: ['model-one'], ollama: ['llama'] } },
      },
    })
    workspace = testApp.store.getters['workspace/get'](workspaceData.id)
    agentType = testApp.getRegistry().get('application', 'agent')
    testApp.mock.onGet('/identities/workspace/1/').reply(200, page([]))
    testApp.mock.onGet('/agent/tools/workspace/1/').reply(200, tools)
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  async function open({
    canCreateIdentity = false,
    hasPermission = () => true,
    posthog = undefined,
  } = {}) {
    // Who can't create an identity starts the setup with no workspace access.
    const app = Object.create(testApp.nuxtApp)
    Object.defineProperty(app, '$hasPermission', {
      value: (operation, ...args) =>
        (operation !== 'identity.create' || canCreateIdentity) &&
        hasPermission(operation, ...args),
    })
    Object.defineProperty(app, '$posthog', { value: posthog })
    const wrapper = await testApp.mount(AgentCreateModal, {
      props: { applicationType: agentType, workspace },
      global: { plugins: [{ install: (vueApp) => (vueApp.$nuxt = app) }] },
    })
    wrapper.vm.show()
    await flushPromises()
    return wrapper
  }

  function mockAgentCreation() {
    vi.spyOn(agentType, 'select').mockResolvedValue(true)
    testApp.mock.onPost('/applications/workspace/1/').reply(200, agentData)
    testApp.mock
      .onGet('/agent/10/configuration/')
      .reply(200, { available_tools: tools })
    testApp.mock.onPatch('/agent/10/configuration/').reply(200, {})
  }

  const button = (wrapper, label) =>
    wrapper.findAll('button').find((item) => item.text() === label)
  const nameInput = (wrapper) => wrapper.get('input')
  const textarea = (wrapper) => wrapper.get('textarea')
  const title = (wrapper) => wrapper.get('h2').text()
  const dropdown = (wrapper, label) =>
    wrapper
      .findAll('.control')
      .find((control) => control.get('.control__label').text().includes(label))
      .get('.dropdown')
  const selected = (wrapper, label) =>
    dropdown(wrapper, label).get('.dropdown__selected').text()
  const setup = (wrapper) =>
    wrapper.findComponent(AgentCreateReviewStep).props('modelValue')

  async function next(wrapper, times = 1) {
    for (let step = 0; step < times; step++) {
      await button(wrapper, 'agent.setupContinue').trigger('click')
      await flushPromises()
    }
  }

  const back = (wrapper) => button(wrapper, 'action.back').trigger('click')

  async function chooseCustomTools(wrapper, label) {
    await choose(
      dropdown(wrapper, 'agent.setupPermissions'),
      'agent.setupPermissionsCustom'
    )
    await wrapper
      .findAll('.agent-tool-permissions__ask-first input')[1]
      .setValue(false)
    await wrapper
      .findAll('.agent-tool-permissions__actions button')
      .find((item) => item.text() === label)
      .trigger('click')
    // A modal closes on a timer that flushPromises doesn't wait for.
    await new Promise((resolve) => setTimeout(resolve))
  }

  test('offers the manual setup directly without an assistant plugin', async () => {
    const wrapper = await open()
    expect(wrapper.find('.choice-items').exists()).toBe(false)
    expect(textarea(wrapper).exists()).toBe(true)
  })

  test('continues once named, and a suggestion fills the setup', async () => {
    const wrapper = await open()
    const input = nameInput(wrapper).element
    await nameInput(wrapper).trigger('focus')
    expect([input.selectionStart, input.selectionEnd]).toEqual([
      0,
      input.value.length,
    ])

    await nameInput(wrapper).setValue(' ')
    expect(
      button(wrapper, 'agent.setupContinue').attributes('disabled')
    ).toBeDefined()

    await wrapper.findAll('.agent-create__suggestion')[3].trigger('click')

    expect(nameInput(wrapper).element.value).toBe(
      'agent.setupSuggestionSummaryName'
    )
    expect(textarea(wrapper).element.value).toBe(
      'agent.setupSuggestionSummaryInstructions'
    )

    await next(wrapper)

    expect(setup(wrapper)).toMatchObject({
      start: 'schedule',
      permissions: 'read',
    })
    expect(wrapper.get('.agent-create__schedule-name').text()).toBe(
      'serviceType.corePeriodicNameWeek'
    )
  })

  test('keeps the values of all three screens when going back', async () => {
    const wrapper = await open()
    await nameInput(wrapper).setValue('Deal scout')
    await textarea(wrapper).setValue('Find companies.')

    await next(wrapper)
    expect(title(wrapper)).toBe('agent.setupReviewTitle')
    expect(textarea(wrapper).element.value).toBe('Find companies.')
    await textarea(wrapper).setValue('Find more companies.')
    await next(wrapper)
    expect(title(wrapper)).toBe('agent.setupModelTitle')
    expect(selected(wrapper, 'agent.model')).toBe('model-one')
    await choose(
      dropdown(wrapper, 'agent.reasoningEffort'),
      'agent.reasoningEffortHigh'
    )

    await back(wrapper)
    expect(title(wrapper)).toBe('agent.setupReviewTitle')
    await next(wrapper)
    expect(selected(wrapper, 'agent.reasoningEffort')).toBe(
      'agent.reasoningEffortHigh'
    )
    await back(wrapper)
    await back(wrapper)

    expect(title(wrapper)).toBe('agent.createApplication')
    expect(nameInput(wrapper).element.value).toBe('Deal scout')
    expect(textarea(wrapper).element.value).toBe('Find more companies.')
  })

  test('sets custom permissions only when the tool modal is done', async () => {
    const wrapper = await open({ canCreateIdentity: true })
    await next(wrapper)

    await chooseCustomTools(wrapper, 'action.cancel')
    expect(selected(wrapper, 'agent.setupPermissions')).toBe(
      'agent.setupPermissionsAsk'
    )
    expect(setup(wrapper).customTools).toBeNull()

    await chooseCustomTools(wrapper, 'agent.toolsDone')

    expect(title(wrapper)).toBe('agent.setupReviewTitle')
    expect(selected(wrapper, 'agent.setupPermissions')).toBe(
      'agent.setupPermissionsCustomSummary - 0'
    )
    expect(setup(wrapper)).toMatchObject({
      permissions: 'custom',
      customTools: {
        allowed_tools: ['list_tables', 'create_rows'],
        ask_first_tools: [],
      },
    })
  })

  test('acts as the identity created from the dropdown', async () => {
    testApp.mock.onPost('/identities/workspace/1/').reply(200, {
      id: 7,
      name: 'Investor',
      workspace_id: 1,
      role_uid: 'VIEWER',
    })
    const wrapper = await open({ canCreateIdentity: true })
    await next(wrapper)

    const picker = dropdown(wrapper, 'agent.setupActsAs')
    await picker.get('.dropdown__selected').trigger('click')
    await picker.get('.select__footer-button').trigger('click')
    await flushPromises()
    expect(setup(wrapper).actsAs.kind).toBe('new')
    await wrapper.get('.modal__box .modal__box input').setValue('Investor')
    await wrapper.get('.modal__box .modal__box form').trigger('submit')
    await flushPromises()

    expect(title(wrapper)).toBe('agent.setupReviewTitle')
    expect(setup(wrapper).actsAs).toEqual({
      kind: 'existing',
      id: 7,
      name: 'Investor',
      roleUid: 'VIEWER',
    })
  })

  test.each([
    ['who may only bind identities', true],
    ['who may do everything but create identities', false],
  ])(
    '%s can find and bind an existing identity on a later page',
    async (_, onlyBind) => {
      mockAgentCreation()
      const identityUrl = '/identities/workspace/1/'
      testApp.mock.onGet(identityUrl).reply(({ params }) => [
        200,
        {
          count: 2,
          results:
            params.page === 1
              ? [{ id: 1, name: 'First', role_uid: 'EDITOR' }]
              : [{ id: 2, name: 'Last', role_uid: 'VIEWER' }],
        },
      ])
      const wrapper = await open({
        hasPermission: (operation) =>
          operation === 'identity.bind' || !onlyBind,
      })
      await textarea(wrapper).setValue('Summarize rows.')
      await next(wrapper)
      const picker = dropdown(wrapper, 'agent.setupActsAs')
      expect(picker.find('.select__footer-button').exists()).toBe(false)
      expect(picker.text()).not.toContain('agent.setupNewIdentity')
      await picker.get('.dropdown__selected').trigger('click')
      await flushPromises()
      await picker.get('.select__items').trigger('scroll')
      await flushPromises()
      await picker.findAll('.select__item-link').at(-2).trigger('click')
      expect(setup(wrapper).actsAs).toEqual({
        kind: 'existing',
        id: 2,
        name: 'Last',
        roleUid: 'VIEWER',
      })
      await next(wrapper)
      await button(wrapper, 'agent.createApplication').trigger('click')
      await flushPromises()
      expect(JSON.parse(testApp.mock.history.patch[0].data)).toMatchObject({
        instructions: 'Summarize rows.',
        run_as_subject_id: 2,
      })
      expect(
        testApp.mock.history.post.some(({ url }) => url === identityUrl)
      ).toBe(false)
    }
  )

  test('updates the automatic role after changing suggestions and saves the displayed role', async () => {
    testApp.store.commit('workspace/SET_ROLES', {
      workspaceId: workspace.id,
      roles: ['BUILDER', 'VIEWER'].map((uid) => ({
        uid,
        name: uid,
        isVisible: true,
      })),
    })
    mockAgentCreation()
    testApp.mock.onPost('/identities/workspace/1/').reply(200, {
      id: 7,
      name: 'Agent',
      workspace_id: 1,
    })
    testApp.mock.onPost('/agent/10/triggers/').reply(200, {})
    const wrapper = await open({ canCreateIdentity: true })
    await next(wrapper)
    expect(selected(wrapper, 'agent.setupActsAs')).toContain('BUILDER')
    await back(wrapper)
    await wrapper.findAll('.agent-create__suggestion')[3].trigger('click')
    await next(wrapper)
    expect(selected(wrapper, 'agent.setupActsAs')).toContain('VIEWER')
    await next(wrapper)
    await button(wrapper, 'agent.createApplication').trigger('click')
    await flushPromises()
    const request = testApp.mock.history.post.find(
      ({ url }) => url === '/identities/workspace/1/'
    )
    expect(JSON.parse(request.data).role_uid).toBe('VIEWER')
  })

  test('a caller without binding permission saves instructions without fetching identities', async () => {
    mockAgentCreation()
    const wrapper = await open({
      canCreateIdentity: true,
      hasPermission: (operation) => operation !== 'identity.bind',
    })
    await textarea(wrapper).setValue('Summarize each week.')
    await next(wrapper)
    expect(dropdown(wrapper, 'agent.setupActsAs').classes()).toContain(
      'dropdown--disabled'
    )
    expect(wrapper.text()).not.toContain('agent.addIdentity')
    expect(
      testApp.mock.history.get.some(
        ({ url }) => url === '/identities/workspace/1/'
      )
    ).toBe(false)
    await next(wrapper)
    await button(wrapper, 'agent.createApplication').trigger('click')
    await flushPromises()
    const values = JSON.parse(testApp.mock.history.patch[0].data)
    expect(values.instructions).toBe('Summarize each week.')
    expect(values).not.toHaveProperty('run_as_subject_id')
  })

  test('needs a model once a provider is chosen', async () => {
    const wrapper = await open()
    await next(wrapper, 2)
    const create = () =>
      button(wrapper, 'agent.createApplication').attributes('disabled')
    expect(create()).toBeUndefined()

    await choose(dropdown(wrapper, 'agent.provider'), 'ollama')
    expect(create()).toBeDefined()

    await choose(dropdown(wrapper, 'agent.model'), 'llama')
    expect(create()).toBeUndefined()
  })

  test.each([
    [
      'the API error code',
      (request) =>
        request.reply(400, {
          error: 'ERROR_REQUEST_BODY_VALIDATION',
          detail: {},
        }),
      'ERROR_REQUEST_BODY_VALIDATION',
    ],
    ['the status', (request) => request.reply(502), 'http_502'],
    ['a lost connection', (request) => request.networkError(), 'network_error'],
  ])('reports a failed creation with %s', async (_, fail, errorCode) => {
    testApp.dontFailOnErrorResponses()
    fail(testApp.mock.onPost('/applications/workspace/1/'))
    const posthog = { capture: vi.fn() }
    const wrapper = await open({ posthog })
    await next(wrapper, 2)

    await button(wrapper, 'agent.createApplication').trigger('click')
    await flushPromises()

    const failed = posthog.capture.mock.calls.filter(
      ([event]) => event === 'agent_create_failed'
    )
    expect(failed).toEqual([
      [
        'agent_create_failed',
        {
          workspace_id: 1,
          origin: 'own',
          suggestion: null,
          error_code: errorCode,
        },
      ],
    ])
  })

  test('stays open with the error when the agent is not created', async () => {
    testApp.dontFailOnErrorResponses()
    const select = vi.spyOn(agentType, 'select').mockResolvedValue(true)
    testApp.mock.onPost('/applications/workspace/1/').reply(400, {
      error: 'ERROR_REQUEST_BODY_VALIDATION',
      detail: {},
    })
    const wrapper = await open()
    await next(wrapper, 2)

    await button(wrapper, 'agent.createApplication').trigger('click')
    await flushPromises()

    expect(wrapper.find('.alert').exists()).toBe(true)
    expect(wrapper.emitted('created')).toBeUndefined()
    expect(select).not.toHaveBeenCalled()
    expect(
      button(wrapper, 'agent.createApplication').attributes('disabled')
    ).toBeUndefined()
  })

  test('shows an error when the tools cannot be read', async () => {
    testApp.dontFailOnErrorResponses()
    testApp.mock.onGet('/agent/tools/workspace/1/').reply(500)
    const posthog = { capture: vi.fn() }

    const wrapper = await open({ posthog })

    expect(wrapper.find('.alert').exists()).toBe(true)
    // Nothing was created yet, so it isn't a failed creation.
    expect(posthog.capture).not.toHaveBeenCalledWith(
      'agent_create_failed',
      expect.anything()
    )
  })

  test('opens the agent and warns about what was not applied', async () => {
    testApp.dontFailOnErrorResponses()
    const select = vi.spyOn(agentType, 'select').mockResolvedValue(true)
    testApp.mock.onPost('/applications/workspace/1/').reply(200, {
      id: 10,
      name: 'Deal scout',
      type: 'agent',
      workspace: { id: 1 },
    })
    testApp.mock.onGet('/agent/10/configuration/').reply(200, {
      available_tools: [],
      web_search_available: false,
      available_action_types: [],
    })
    testApp.mock.onPatch('/agent/10/configuration/').reply(500)
    const wrapper = await open()
    await nameInput(wrapper).setValue('Deal scout')
    await textarea(wrapper).setValue('Find companies.')
    await next(wrapper, 2)

    await button(wrapper, 'agent.createApplication').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('created')[0][0].id).toBe(10)
    expect(select).toHaveBeenCalledWith(expect.objectContaining({ id: 10 }))
    expect(wrapper.find('.modal__box').exists()).toBe(false)
    expect(testApp.store.state.toast.items).toEqual([
      expect.objectContaining({
        type: 'warning',
        title: 'agent.setupPartialTitle',
      }),
    ])
  })

  test.each([
    [2, 'suggestion', 'agent.setupSuggestionTriage'],
    [null, 'own', null],
  ])(
    'tells PostHog the steps shown and how the agent was created (%s)',
    async (suggestionIndex, origin, suggestion) => {
      mockAgentCreation()
      const posthog = { capture: vi.fn() }
      const wrapper = await open({ posthog })
      if (suggestionIndex === null) {
        await nameInput(wrapper).setValue('Deal scout')
      } else {
        await wrapper
          .findAll('.agent-create__suggestion')
          [suggestionIndex].trigger('click')
      }
      await next(wrapper, 2)
      await back(wrapper)
      await next(wrapper)

      await button(wrapper, 'agent.createApplication').trigger('click')
      await flushPromises()

      const viewed = (step, stepOrigin = origin) => [
        'agent_create_step_viewed',
        { workspace_id: 1, step, origin: stepOrigin, model_count: 2 },
      ]
      expect(posthog.capture.mock.calls).toEqual([
        viewed('describe', null),
        viewed('review'),
        viewed('model'),
        viewed('review'),
        viewed('model'),
        [
          'agent_create_finished',
          { workspace_id: 1, agent_id: 10, origin, suggestion },
        ],
      ])
    }
  )
})
