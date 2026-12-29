import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { ref } from 'vue'
import AgentApprovalCard from '@baserow/modules/agent/components/AgentApprovalCard'
import AgentPendingApprovalsContext from '@baserow/modules/agent/components/AgentPendingApprovalsContext'
import * as vueI18n from 'vue-i18n'
import service from '@baserow/modules/core/services/chatRuns'
import { registerRealtimeEvents } from '@baserow/modules/agent/realtime'
import { pendingApprovals } from '@baserow/modules/agent/utils/replies'
import agentEn from '@baserow/modules/agent/locales/en.json'
import {
  agentData,
  composer,
  composerExists,
  conversation,
  conversationsPage,
  createAgentPage,
  deferredReply,
  destroyAgentPage,
  message,
  messages,
  mockAgent,
  mockApprovals,
  mockConversations,
  mockMessages,
  mockSendMessage,
  mockStartConversation,
  page,
  selectConversation,
  selected,
  sendMessage,
  sharedConversation,
  sentBodies,
  stop,
} from './helpers'

vi.mock('@baserow/modules/core/services/chatRuns', () => ({ default: vi.fn() }))

const chat = conversation('conversation-a', 'Conversation A')
const prompt = message('m1', 'Add the companies', { id: 1 })
const read = {
  id: 'read',
  tool: 'list_tables',
  status: 'done',
  changes_data: false,
  input: {},
  facts: {},
}
const heldStep = (id, status) => ({
  id: `step-${id}`,
  tool: 'create_rows',
  status,
  changes_data: true,
  input: {
    requested_count: 3,
    values: { table_id: 1, rows: [{ Name: `Company ${id}` }] },
  },
  facts: {},
})
const approval = (
  id,
  status = 'pending',
  { reason = '', pause = 1, tool = 'create_rows', heldByTest = false } = {}
) => ({
  id,
  step_id: `step-${id}`,
  tool,
  status,
  reason,
  pause,
  held_by_test: heldByTest,
})
const reply = (
  status,
  approvals,
  { runId = null, stepStatus, steps } = {}
) => ({
  ...message('reply-2', 'Adding them.', {
    id: 2,
    role: 'assistant',
    status,
    runId,
    steps: steps || [
      read,
      ...approvals.map(({ id, status: decision }) =>
        heldStep(
          id,
          stepStatus || (decision === 'rejected' ? 'rejected' : 'waiting')
        )
      ),
    ],
  }),
  approvals,
})

const card = (wrapper) => wrapper.get('.agent-approval')
const cards = (wrapper) => wrapper.findAll('.agent-approval')
const texts = (elements) => elements.map((element) => element.text())
const title = (wrapper) => card(wrapper).get('.agent-approval__title').text()
const batchDecisions =
  '.agent-approval__actions button:not(.agent-approval__always-allow)'
const headerButtons = (wrapper) => card(wrapper).findAll(batchDecisions)
const items = (wrapper) => card(wrapper).findAll('.agent-approval__item')
const itemButtons = (item) =>
  item.findAll('.agent-approval__item-actions button')
const decisions = (wrapper) =>
  texts(card(wrapper).findAll('.agent-approval__decision'))
const announcement = (wrapper) =>
  card(wrapper).get('.agent-approval__announcement[role="status"]').text()
const alwaysAllow = (wrapper) =>
  card(wrapper).find('.agent-approval__always-allow')
const activity = (wrapper) => wrapper.get('.chat-composer__activity')
const waitingDot = (wrapper) =>
  wrapper.find('.agent-conversations__status--waiting').exists()
const inModal = (selector) => document.body.querySelector(selector)
const modalButton = (text) =>
  [
    ...document.body.querySelectorAll('.agent-reject-modal__actions button'),
  ].find((button) => button.textContent.trim() === text)

describe('Agent tool approvals', () => {
  let testApp, agent, mount, allowed, api, streams, cursor

  beforeEach(async () => {
    ;({ testApp, agent, mount, allowed } = await createAgentPage())
    testApp.authenticate({ id: 1 })
    streams = {}
    cursor = 0
    api = {
      get: vi.fn().mockResolvedValue({ status: 'running' }),
      cancel: vi.fn().mockResolvedValue({ status: 'running' }),
      stream: vi.fn((runId, from, onRecord) => {
        streams[runId] = onRecord
        return new Promise(() => {})
      }),
    }
    service.mockReturnValue(api)
  })

  afterEach(() => destroyAgentPage(testApp))

  async function receive(runId, kind, data) {
    await streams[runId]({ kind, data, cursor: `a:${++cursor}-0` })
    await flushPromises()
  }
  const finish = (runId, saved) =>
    receive(runId, 'run.finished', { status: 'completed', message: saved })
  const messageReads = () =>
    testApp.mock.history.get.filter(({ url }) => url.includes('/messages/'))
  const configurationReads = () =>
    testApp.mock.history.get.filter(
      ({ url }) => url === '/agent/10/configuration/'
    ).length

  async function openReply(saved, ...later) {
    mockConversations(
      testApp,
      conversationsPage([
        { ...chat, pending_approval_count: pendingApprovals(saved).length },
      ])
    )
    mockMessages(testApp, chat.uuid, page([prompt, saved]), ...later)
    const wrapper = await mount()
    await selectConversation(wrapper, chat.title)
    return wrapper
  }
  const openWaitingReply = (approvals, ...later) =>
    openReply(reply('waiting', approvals), ...later)

  async function useEnglishAgentCopy() {
    const { createI18n } = await vi.importActual('vue-i18n')
    const english = createI18n({
      legacy: false,
      locale: 'en',
      messages: { en: agentEn },
    }).global.t
    const useI18n = vueI18n.useI18n
    vi.spyOn(vueI18n, 'useI18n').mockImplementation((...args) => {
      const composer = useI18n(...args)
      return {
        ...composer,
        t: (key, ...values) =>
          key.startsWith('agent.')
            ? english(key, ...values)
            : composer.t(key, ...values),
      }
    })
  }

  test('a collapsed rename approval shows the current and proposed names', async () => {
    await useEnglishAgentCopy()
    const rename = {
      ...heldStep(1, 'waiting'),
      tool: 'update_database',
      input: {
        values: { database: 'Marketing Ops', new_name: 'Growth Team' },
      },
    }
    const wrapper = await openReply(
      reply('waiting', [{ ...approval(1), tool: 'update_database' }], {
        steps: [rename],
      })
    )
    const [item] = items(wrapper)

    expect(item.get('.agent-approval__item-title').text()).toBe(
      'Rename database: Marketing Ops → Growth Team'
    )
    expect(item.find('pre').exists()).toBe(false)
    await item.get('.agent-approval__details-toggle').trigger('click')
    expect(
      item
        .findAll('tr')
        .map((row) => [row.get('th').text(), row.get('td').text()])
    ).toEqual([
      ['database', 'Marketing Ops'],
      ['new_name', 'Growth Team'],
    ])
  })

  test.each(['approved', 'rejected'])(
    'keeps a saved %s decision when an older message snapshot arrives',
    async (status) => {
      const reading = deferredReply()
      const initial = [approval(1), approval(2), approval(3)]
      mockApprovals(
        testApp,
        chat.uuid,
        reply('waiting', [approval(1, status), approval(2), approval(3)]),
        reply(
          'running',
          [
            approval(1, status),
            approval(2, 'approved'),
            approval(3, 'approved'),
          ],
          { runId: 'run-2' }
        )
      )
      const wrapper = await openWaitingReply(initial, reading.reply)
      testApp.getRegistry().get('chatRunType', 'agent').refreshChat(chat.id)
      await flushPromises()

      if (status === 'approved') {
        await itemButtons(items(wrapper)[0]).at(-1).trigger('click')
      } else {
        await itemButtons(items(wrapper)[0]).at(-2).trigger('click')
        await flushPromises()
        modalButton('agent.reject').click()
      }
      await flushPromises()
      expect(decisions(wrapper)).toEqual([`agent.${status}`])

      reading.resolve(200, page([prompt, reply('waiting', initial)]))
      await flushPromises()

      expect(decisions(wrapper)).toEqual([`agent.${status}`])
      await headerButtons(wrapper)[1].trigger('click')
      await flushPromises()
      expect(sentBodies(testApp)).toEqual([
        { decisions: [{ id: 1, approved: status === 'approved' }] },
        {
          decisions: [
            { id: 2, approved: true },
            { id: 3, approved: true },
          ],
        },
      ])
      expect(messageReads()).toHaveLength(2)
    }
  )

  test.each(['earlier pause', 'omitted approvals'])(
    'keeps a later pause when a snapshot has %s',
    async (older) => {
      const reading = deferredReply()
      mockApprovals(
        testApp,
        chat.uuid,
        reply('running', [approval(1, 'approved')], { runId: 'run-2' }),
        reply('running', [approval(1, 'approved'), approval(2, 'approved')], {
          runId: 'run-3',
        })
      )
      const wrapper = await openWaitingReply([approval(1)], reading.reply)
      testApp.getRegistry().get('chatRunType', 'agent').refreshChat(chat.id)
      await flushPromises()
      await headerButtons(wrapper)[1].trigger('click')
      await flushPromises()
      await finish(
        'run-2',
        reply(
          'waiting',
          [approval(1, 'approved'), approval(2, 'pending', { pause: 2 })],
          {
            steps: [read, heldStep(1, 'done'), heldStep(2, 'waiting')],
          }
        )
      )
      const snapshot = reply('running', [approval(1, 'approved')], {
        runId: 'run-2',
      })
      if (older === 'omitted approvals') delete snapshot.approvals
      reading.resolve(200, page([prompt, snapshot]))
      await flushPromises()

      expect(cards(wrapper)).toHaveLength(2)
      expect(card(wrapper).get('.agent-approval__step-status').text()).toBe(
        'toolPresentation.statusDone'
      )
      expect(activity(wrapper).text()).toBe('agent.waitingForApproval')
      expect(composer(wrapper).element.disabled).toBe(true)
      await wrapper.findAll(batchDecisions)[1].trigger('click')
      await flushPromises()
      expect(sentBodies(testApp).at(-1)).toEqual({
        decisions: [{ id: 2, approved: true }],
      })
      expect(messageReads()).toHaveLength(2)
    }
  )

  test('a delayed run snapshot cannot undo decisions made after a reconnect', async () => {
    const reading = deferredReply()
    mockApprovals(
      testApp,
      chat.uuid,
      reply('running', [approval(1, 'approved')], { runId: 'run-2' }),
      reply('running', [approval(1, 'approved'), approval(2, 'approved')], {
        runId: 'run-3',
      })
    )
    const wrapper = await openWaitingReply([approval(1)], reading.reply)
    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()
    testApp.getRegistry().get('chatRunType', 'agent').refreshChat(chat.id)
    await flushPromises()
    const paused = reply(
      'waiting',
      [approval(1, 'approved'), approval(2, 'pending', { pause: 2 })],
      { steps: [read, heldStep(1, 'done'), heldStep(2, 'waiting')] }
    )
    reading.resolve(200, page([prompt, paused]))
    await flushPromises()
    await wrapper.findAll(batchDecisions)[1].trigger('click')
    await flushPromises()
    expect(decisions(wrapper)).toEqual(['agent.approved', 'agent.approved'])

    await finish('run-2', paused)

    expect(decisions(wrapper)).toEqual(['agent.approved', 'agent.approved'])
    expect(wrapper.findAll(batchDecisions)).toHaveLength(0)
    expect(stop(wrapper).exists()).toBe(true)
  })

  test('accepts a newer snapshot with another pause and pending approval', async () => {
    const reading = deferredReply()
    mockApprovals(
      testApp,
      chat.uuid,
      reply('running', [approval(1, 'approved')], { runId: 'run-2' })
    )
    const wrapper = await openWaitingReply([approval(1)], reading.reply)
    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()
    testApp.getRegistry().get('chatRunType', 'agent').refreshChat(chat.id)
    await flushPromises()
    reading.resolve(
      200,
      page([
        prompt,
        reply(
          'waiting',
          [approval(1, 'approved'), approval(2, 'pending', { pause: 2 })],
          {
            steps: [read, heldStep(1, 'done'), heldStep(2, 'waiting')],
          }
        ),
      ])
    )
    await flushPromises()

    expect(cards(wrapper)).toHaveLength(2)
    expect(card(wrapper).get('.agent-approval__step-status').text()).toBe(
      'toolPresentation.statusDone'
    )
    expect(texts(wrapper.findAll(batchDecisions))).toEqual([
      'agent.rejectAll',
      'agent.approveAll',
    ])
  })

  test('a reply that pauses asks for approval of its step', async () => {
    const useI18n = vueI18n.useI18n
    vi.spyOn(vueI18n, 'useI18n').mockImplementation((...args) => {
      const composer = useI18n(...args)
      return {
        ...composer,
        t: (key, ...values) =>
          key === 'agent.waitingForApproval'
            ? 'Waiting for your approval'
            : composer.t(key, ...values),
      }
    })
    mockStartConversation(testApp, ({ data }) => {
      const body = JSON.parse(data)
      return [
        200,
        {
          conversation: conversation(body.uuid, body.content, undefined, 5),
          message: message(body.message_uuid, body.content, { id: 1 }),
          reply: reply('running', [], { runId: 'run-1' }),
        },
      ]
    })
    const wrapper = await mount()
    await sendMessage(wrapper, 'Add the companies')

    await finish('run-1', reply('waiting', [approval(1)]))

    expect(wrapper.findAll('.chat-step-group')).toHaveLength(1)
    expect(title(wrapper)).toBe('agent.approvalRequest')
    expect(texts(headerButtons(wrapper))).toEqual([
      'agent.rejectAll',
      'agent.approveAll',
    ])
    const [item] = items(wrapper)
    expect(item.get('.agent-approval__item-title').text()).toBe(
      'agent.toolCreateRowsRequestedCount - 3'
    )
    expect(texts(itemButtons(item))).toEqual([
      'agent.alwaysAllow',
      'agent.reject',
      'agent.approve',
    ])
    expect(item.get('.agent-approval__tool').text()).toBe('create_rows')
    expect(item.find('pre').exists()).toBe(false)
    await item.get('.agent-approval__details-toggle').trigger('click')
    expect(item.get('table').text()).toContain('Company 1')
    expect(item.get('.agent-approval__details-toggle').text()).toBe(
      'agent.hideDetails'
    )
    expect(wrapper.find('.chat-message__bubble--error').exists()).toBe(false)
    expect(wrapper.get('.agent-chat__announcement[role="status"]').text()).toBe(
      'Waiting for your approval'
    )
    expect(activity(wrapper).classes()).toEqual(
      expect.arrayContaining([
        'chat-composer__activity--visible',
        'chat-composer__activity--waiting',
      ])
    )
    expect(activity(wrapper).text()).toBe('Waiting for your approval')
    expect(composer(wrapper).element.disabled).toBe(true)
    expect(composer(wrapper).attributes('placeholder')).toBe(
      'agent.approvalPlaceholder'
    )
  })

  test('a reloaded reply asks for approval of each of several steps', async () => {
    const wrapper = await openWaitingReply([approval(1), approval(2)])

    expect(texts(headerButtons(wrapper))).toEqual([
      'agent.rejectAll',
      'agent.approveAll',
    ])
    expect(items(wrapper).map((item) => texts(itemButtons(item)))).toEqual([
      ['agent.reject', 'agent.approve'],
      ['agent.reject', 'agent.approve'],
    ])
    expect(activity(wrapper).text()).toBe('agent.waitingForApprovalSteps - 2')
    expect(composer(wrapper).element.disabled).toBe(true)
  })

  test('a later pause gets its own card after the reviewed one', async () => {
    const wrapper = await openReply(
      reply(
        'waiting',
        [approval(1, 'approved'), approval(2, 'pending', { pause: 2 })],
        {
          steps: [read, heldStep(1, 'done'), heldStep(2, 'waiting')],
        }
      )
    )

    expect(
      cards(wrapper).map((item) => item.get('.agent-approval__title').text())
    ).toEqual(['agent.approvalReviewed', 'agent.approvalRequest'])
    expect(texts(cards(wrapper)[1].findAll(batchDecisions))).toEqual([
      'agent.rejectAll',
      'agent.approveAll',
    ])
  })

  test('a read between the held writes of a pause follows their card', async () => {
    const wrapper = await openReply(
      reply('waiting', [approval(1), approval(2)], {
        steps: [heldStep(1, 'waiting'), read, heldStep(2, 'waiting')],
      })
    )

    expect(
      wrapper
        .findAll('.agent-approval, .chat-step-group')
        .map((element) => element.classes()[0])
    ).toEqual(['agent-approval', 'chat-step-group'])
    expect(items(wrapper)).toHaveLength(2)
    expect(texts(headerButtons(wrapper))).toEqual([
      'agent.rejectAll',
      'agent.approveAll',
    ])
  })

  test.each([
    ['stopped', 'statusStopped', 'iconoir-minus-circle'],
    ['failed', 'statusFailed', 'iconoir-warning-triangle'],
  ])(
    'an approved step displays its %s outcome',
    async (stepStatus, label, icon) => {
      const wrapper = await openReply(
        reply('failed', [approval(1, 'approved')], { stepStatus })
      )

      const item = items(wrapper)[0]
      const status = item.get(
        stepStatus === 'failed'
          ? '.chat-tool-failure'
          : '.agent-approval__step-status'
      )
      expect(status.text()).toBe(`toolPresentation.${label}`)
      expect(status.find(`.${icon}`).exists()).toBe(true)
      expect(item.get('.agent-approval__item-title').text()).toBe(
        'agent.toolCreateRowsRequestedCount - 3'
      )
      expect(decisions(wrapper)).toEqual([])
    }
  )

  test.each([
    [true, true],
    [false, true],
    [true, false],
    [true, undefined],
  ])(
    'builder access (%s) and private details (%s) control the history refresh',
    async (builder, hasDiagnostics) => {
      allowed.value = (operation) =>
        builder || operation !== 'application.update'
      const publicReason = 'The email service did not confirm delivery.'
      const fetchDetails = builder && hasDiagnostics !== false
      const approved = [approval(1, 'approved')]
      const ended = reply('completed', approved, {
        steps: [
          {
            ...heldStep(1, 'failed'),
            error_code: 'failed',
            error_message: publicReason,
          },
        ],
      })
      const diagnosis = 'The SMTP server did not answer'
      const wrapper = await openReply(
        reply('running', approved, { runId: 'run-2' }),
        page([prompt, { ...ended, tool_errors: { 'step-1': diagnosis } }])
      )
      await finish('run-2', { ...ended, has_tool_errors: hasDiagnostics })
      expect(messageReads()).toHaveLength(fetchDetails ? 2 : 1)
      const failure = items(wrapper)[0].get('.chat-tool-failure')
      expect(failure.text()).toBe('toolPresentation.statusFailed')
      expect(items(wrapper)[0].text()).not.toContain(diagnosis)
      await failure.trigger('click')
      expect(wrapper.get('.chat-tool-failure__reason').text()).toBe(
        fetchDetails ? diagnosis : publicReason
      )
    }
  )

  test('a reviewed batch counts each call once when an approved call fails', async () => {
    const wrapper = await openReply(
      reply(
        'completed',
        [
          approval(1, 'approved'),
          approval(2, 'approved'),
          approval(3, 'rejected'),
        ],
        {
          steps: [
            heldStep(1, 'failed'),
            heldStep(2, 'done'),
            heldStep(3, 'rejected'),
          ],
        }
      )
    )
    expect(
      texts(card(wrapper).findAll('.agent-approval__summary span'))
    ).toEqual([
      'agent.approvalFailedCount - 1',
      'agent.approvalCompletedCount - 1',
      'agent.approvalRejectedCount - 1',
    ])
    expect(decisions(wrapper)).toEqual(['agent.rejected'])
  })

  test('an approved step that partly failed lists the items it missed', async () => {
    const partlyDone = {
      ...heldStep(1, 'done'),
      item_errors: [{ item: 'Company 1', code: 'conflict', message: 'Taken.' }],
    }
    const wrapper = await openReply(
      reply('completed', [approval(1, 'approved')], {
        steps: [read, partlyDone],
      })
    )

    const item = items(wrapper)[0]
    const status = item.get('.agent-approval__step-status')
    expect(status.text()).toBe('toolPresentation.statusPartial')
    expect(status.find('.iconoir-warning-circle').exists()).toBe(true)
    expect(item.get('.agent-approval__item-note').text()).toBe(
      'Company 1: Taken.'
    )
  })

  test('approving all steps follows the resumed reply', async () => {
    const decision = deferredReply()
    mockApprovals(testApp, chat.uuid, decision.reply)
    const wrapper = await openWaitingReply([approval(1), approval(2)])
    await testApp.store.dispatch('application/forceUpdate', {
      application: agent,
      data: { pending_count: 2 },
    })
    expect(waitingDot(wrapper)).toBe(true)
    const reads = configurationReads()

    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()
    expect(
      card(wrapper)
        .findAll('button:not(.agent-approval__details-toggle)')
        .map((button) => button.element.disabled)
    ).toEqual(Array(7).fill(true))
    expect(
      card(wrapper).get('.agent-approval__saving').attributes('role')
    ).toBe('status')
    const approved = [approval(1, 'approved'), approval(2, 'approved')]
    decision.resolve(200, reply('running', approved, { runId: 'run-2' }))
    await flushPromises()
    expect(title(wrapper)).toBe('agent.approvalReviewed')
    expect(messages(wrapper)).toEqual(['Add the companies', 'Adding them.'])
    expect(waitingDot(wrapper)).toBe(false)
    // Success waits for the ordinary count event, with no speculative arithmetic
    // or extra application read.
    expect(agent.pending_count).toBe(2)
    expect(
      testApp.mock.history.get.filter(({ url }) => url === '/applications/10/')
    ).toHaveLength(0)

    expect(sentBodies(testApp)).toEqual([
      {
        decisions: [
          { id: 1, approved: true },
          { id: 2, approved: true },
        ],
      },
    ])
    expect(configurationReads()).toBe(reads)
    expect(api.stream.mock.calls.map(([runId]) => runId)).toEqual(['run-2'])
    expect(stop(wrapper).exists()).toBe(true)
    expect(activity(wrapper).text()).toBe('agent.thinking')
    expect(composer(wrapper).element.disabled).toBe(false)

    expect(decisions(wrapper)).toEqual(['agent.approved', 'agent.approved'])
    for (const step of [read, heldStep(1, 'done'), heldStep(2, 'running')]) {
      await receive('run-2', 'step', step)
    }
    const statuses = () =>
      texts(card(wrapper).findAll('.agent-approval__step-status'))
    expect(statuses()).toEqual([
      'toolPresentation.statusDone',
      'toolPresentation.statusRunning',
    ])
    expect(card(wrapper).findAll('.chat-step-group__spinner')).toHaveLength(1)
    expect(decisions(wrapper)).toEqual([])

    await finish('run-2', reply('completed', approved, { stepStatus: 'done' }))
    expect(statuses()).toEqual([
      'toolPresentation.statusDone',
      'toolPresentation.statusDone',
    ])
    expect(card(wrapper).find('.chat-step-group__spinner').exists()).toBe(false)
    expect(card(wrapper).get('.agent-approval__summary').text()).toBe(
      'agent.approvalCompletedCount - 2'
    )
    expect(headerButtons(wrapper)).toHaveLength(0)
  })

  test('always allow approves every pending step and re-reads the configuration', async () => {
    mockApprovals(
      testApp,
      chat.uuid,
      reply('running', [approval(1, 'approved'), approval(2, 'approved')], {
        runId: 'run-2',
      })
    )
    await useEnglishAgentCopy()
    const wrapper = await openWaitingReply([approval(1), approval(2)])
    const reads = configurationReads()
    expect(alwaysAllow(wrapper).text()).toBe('agent.alwaysAllow')
    expect(alwaysAllow(wrapper).attributes('title')).toBe(
      'Approve now and let this agent use Create rows without asking for approval again.'
    )

    expect(alwaysAllow(wrapper).element.tagName).toBe('BUTTON')
    await alwaysAllow(wrapper).trigger('click')
    await flushPromises()

    expect(sentBodies(testApp)).toEqual([
      {
        decisions: [
          { id: 1, approved: true },
          { id: 2, approved: true },
        ],
        always_allow: true,
      },
    ])
    expect(configurationReads()).toBe(reads + 1)
    expect(alwaysAllow(wrapper).exists()).toBe(false)
  })

  test('always approving the last pending row submits only that call', async () => {
    mockApprovals(
      testApp,
      chat.uuid,
      reply('running', [approval(1, 'approved'), approval(2, 'approved')])
    )
    const wrapper = await openWaitingReply([
      approval(1, 'approved'),
      approval(2),
    ])
    const [reviewed, pending] = items(wrapper)
    expect(itemButtons(reviewed)).toHaveLength(0)
    expect(alwaysAllow(wrapper).text()).toBe('agent.alwaysAllow')
    expect(texts(itemButtons(pending))).toEqual([
      'agent.alwaysAllow',
      'agent.reject',
      'agent.approve',
    ])
    expect(itemButtons(pending)[0].attributes('title')).toBe(
      alwaysAllow(wrapper).attributes('title')
    )
    await itemButtons(pending)[0].trigger('click')
    await flushPromises()
    expect(sentBodies(testApp)).toEqual([
      { decisions: [{ id: 2, approved: true }], always_allow: true },
    ])
  })

  test('the tooltip names each pending tool once and explains future approval', async () => {
    await useEnglishAgentCopy()
    const wrapper = await openWaitingReply([
      approval(1),
      approval(2, 'pending', { tool: 'delete_rows' }),
      approval(3),
      approval(4, 'approved', { tool: 'update_rows' }),
    ])

    expect(alwaysAllow(wrapper).text()).toBe('agent.alwaysAllow')
    expect(alwaysAllow(wrapper).attributes('title')).toBe(
      'Approve now and let this agent use Create rows and Delete rows without asking for approval again.'
    )
  })

  test.each([
    ['only the test holds every call', [true, true], 2, false],
    ['one call asks anyway', [true, false], 1, true],
  ])('when %s', async (_, flags, notes, offersAlwaysAllow) => {
    const wrapper = await openWaitingReply(
      flags.map((heldByTest, index) =>
        approval(index + 1, 'pending', { heldByTest })
      )
    )
    const shown = card(wrapper)
      .findAll('.agent-approval__item-note')
      .filter((note) => note.text() === 'agent.approvalHeldByTest')
    expect(shown).toHaveLength(notes)
    expect(alwaysAllow(wrapper).exists()).toBe(offersAlwaysAllow)
  })

  test('a web page the test holds shows its whole address', async () => {
    await useEnglishAgentCopy()
    const url = `https://example.com/?q=${'x'.repeat(480)}`
    const step = {
      ...heldStep(1, 'waiting'),
      tool: 'web_fetch',
      changes_data: false,
      input: { url },
    }
    const held = approval(1, 'pending', { tool: 'web_fetch', heldByTest: true })
    const wrapper = await openReply(reply('waiting', [held], { steps: [step] }))
    const [item] = items(wrapper)

    expect(item.get('.agent-approval__item-title').text()).toBe(
      'Open a web page'
    )
    expect(item.get('.agent-approval__item-description').text()).toBe(url)
    expect(item.text()).toContain('agent.approvalHeldByTest')
    expect(alwaysAllow(wrapper).exists()).toBe(false)
  })

  test('always approving names only the tools that ask anyway', async () => {
    await useEnglishAgentCopy()
    const wrapper = await openWaitingReply([
      approval(1, 'pending', { heldByTest: true }),
      approval(2, 'pending', { tool: 'delete_rows' }),
    ])

    expect(alwaysAllow(wrapper).attributes('title')).toBe(
      'Approve now and let this agent use Delete rows without asking for approval again.'
    )
  })

  test('the last pending MCP tool is named with its server on both buttons', async () => {
    await useEnglishAgentCopy()
    const tool = 'mcp_1_send'
    const step = {
      ...heldStep(1, 'waiting'),
      tool,
      input: { tool: 'Send email', server: 'Mail' },
    }
    const wrapper = await openReply(
      reply('waiting', [approval(1, 'pending', { tool })], { steps: [step] })
    )
    const buttons = card(wrapper).findAll('.agent-approval__always-allow')
    expect(buttons.map((button) => button.attributes('title'))).toEqual([
      'Approve now and let this agent use Send email in Mail without asking for approval again.',
      'Approve now and let this agent use Send email in Mail without asking for approval again.',
    ])
  })

  test('always allow is offered only to members who can edit the configuration', async () => {
    allowed.value = (operation) => operation !== 'application.update'
    const wrapper = await openWaitingReply([approval(1)])

    expect(alwaysAllow(wrapper).exists()).toBe(false)
    expect(headerButtons(wrapper)).toHaveLength(2)
  })

  test.each([
    [true, false],
    [false, true],
  ])(
    'trigger follow-ups use the continue permission (%s) and approvals the approval permission (%s)',
    async (canContinue, canApprove) => {
      const denied = [
        !canContinue && 'agent_application.continue_triggered_conversation',
        !canApprove && 'agent_application.approve_tool_calls',
      ]
      allowed.value = (operation) => !denied.includes(operation)
      const disabled = !canApprove
      const shared = sharedConversation('digest', 'Daily digest')
      mockConversations(
        testApp,
        conversationsPage([{ ...shared, pending_approval_count: 1 }])
      )
      mockMessages(
        testApp,
        shared.uuid,
        page([
          message('t1', 'Tick', { id: 1, role: 'trigger' }),
          reply('waiting', [approval(1)]),
        ])
      )
      mockApprovals(
        testApp,
        shared.uuid,
        reply('running', [approval(1, 'approved')], { runId: 'run-2' })
      )
      const wrapper = await mount()
      await selectConversation(wrapper, shared.title)

      expect(composerExists(wrapper)).toBe(canContinue)
      expect(title(wrapper)).toBe(
        disabled ? 'agent.approvalRequestReadOnly' : 'agent.approvalRequest'
      )
      expect(
        headerButtons(wrapper).map((button) => button.element.disabled)
      ).toEqual([disabled, disabled])
      await headerButtons(wrapper)[1].trigger('click')
      await flushPromises()

      expect(sentBodies(testApp)).toEqual(
        canApprove ? [{ decisions: [{ id: 1, approved: true }] }] : []
      )
    }
  )

  test('requests two named approvers while keeping the conversation private', async () => {
    const people = [
      { id: 2, name: 'Alice' },
      { id: 3, name: 'Bob' },
    ]
    const endpoint = `/agent/10/conversations/${chat.uuid}/approvers/`
    testApp.mock.onGet(endpoint).reply(200, { count: 2, results: people })
    testApp.mock
      .onPost(endpoint)
      .reply(200, { ...chat, participants: [...chat.participants, ...people] })
    const wrapper = await openWaitingReply([approval(1)])
    await wrapper.get('.agent-audience button').trigger('click')
    for (const person of people) {
      document.body.querySelector('.modal__box .dropdown__selected').click()
      await flushPromises()
      Array.from(
        document.body.querySelectorAll('.modal__box .select__item-link')
      )
        .find((el) => el.textContent.includes(person.name))
        .click()
      await flushPromises()
    }
    expect(document.querySelectorAll('.agent-approvers__item')).toHaveLength(2)
    Array.from(document.querySelectorAll('.modal__box button'))
      .find((el) => el.textContent.trim() === 'agent.askForApproval')
      .click()
    await flushPromises()
    expect(JSON.parse(testApp.mock.history.post.at(-1).data)).toEqual({
      user_ids: [2, 3],
    })
    expect(wrapper.get('.agent-audience__participants').text()).toBe(
      'agent.privateWith'
    )
  })

  test('rejecting one step sends the reason given in the modal', async () => {
    mockApprovals(
      testApp,
      chat.uuid,
      reply('waiting', [
        approval(1, 'rejected', { reason: 'Wrong table' }),
        approval(2),
      ])
    )
    const wrapper = await openWaitingReply([approval(1), approval(2)])

    await headerButtons(wrapper)[0].trigger('click')
    expect(inModal('.box__title').textContent).toBe('agent.rejectStepsTitle')
    modalButton('action.cancel').click()
    await flushPromises()
    await itemButtons(items(wrapper)[0]).at(-2).trigger('click')
    expect(inModal('.box__title').textContent).toBe('agent.rejectStepTitle')
    const reason = inModal('.agent-reject-modal textarea')
    expect(reason.maxLength).toBe(1000)
    reason.value = '  Wrong table '
    reason.dispatchEvent(new Event('input'))
    modalButton('agent.reject').click()
    await flushPromises()

    expect(sentBodies(testApp)).toEqual([
      { decisions: [{ id: 1, approved: false, reason: 'Wrong table' }] },
    ])
    expect(decisions(wrapper)).toEqual(['agent.rejected'])
    expect(texts(headerButtons(wrapper))).toEqual([
      'agent.rejectAll',
      'agent.approveAll',
    ])
    expect(activity(wrapper).text()).toBe('agent.waitingForApproval')
  })

  test('rejecting in a visitor conversation warns that the reason may reach the visitor', async () => {
    mockConversations(
      testApp,
      conversationsPage([
        {
          ...chat,
          shared: true,
          started_by_channel: true,
          pending_approval_count: 1,
        },
      ])
    )
    mockMessages(
      testApp,
      chat.uuid,
      page([prompt, reply('waiting', [approval(1)])])
    )
    const wrapper = await mount()
    await selectConversation(wrapper, chat.title)

    await headerButtons(wrapper)[0].trigger('click')

    expect(inModal('.agent-reject-modal__description').textContent.trim()).toBe(
      'agent.rejectStepVisitorDescription'
    )
  })

  test.each(['cancel', 'Escape'])(
    'keeps rejection keyboard focus in the dialog and restores it on %s',
    async (dismiss) => {
      const wrapper = await openWaitingReply([approval(1)])
      const opener = headerButtons(wrapper)[0]
      // Pointer opening must return to its actual trigger, even when it wasn't
      // focused. Escape exercises opening from a keyboard-focused trigger.
      headerButtons(wrapper)[dismiss === 'cancel' ? 1 : 0].element.focus()
      await opener.trigger('click')
      await flushPromises()

      const dialog = inModal('.agent-reject-modal')
      const reason = dialog.querySelector('textarea')
      const reject = modalButton('agent.reject')
      expect(dialog.getAttribute('role')).toBe('dialog')
      expect(dialog.getAttribute('aria-modal')).toBe('true')
      expect(
        document.getElementById(dialog.getAttribute('aria-labelledby'))
      ).toBe(dialog.querySelector('.box__title'))
      expect(document.activeElement).toBe(reason)

      const backwards = new KeyboardEvent('keydown', {
        key: 'Tab',
        shiftKey: true,
        bubbles: true,
        cancelable: true,
      })
      reason.dispatchEvent(backwards)
      expect(backwards.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(reject)

      const forwards = new KeyboardEvent('keydown', {
        key: 'Tab',
        bubbles: true,
        cancelable: true,
      })
      reject.dispatchEvent(forwards)
      expect(forwards.defaultPrevented).toBe(true)
      expect(document.activeElement).toBe(reason)
      expect(sentBodies(testApp)).toEqual([])

      if (dismiss === 'cancel') modalButton('action.cancel').click()
      else window.dispatchEvent(new KeyboardEvent('keyup', { key: 'Escape' }))
      await flushPromises()
      expect(document.activeElement).toBe(opener.element)
      expect(sentBodies(testApp)).toEqual([])
    }
  )

  test('re-reads the reply and count when a step was already decided elsewhere', async () => {
    testApp.dontFailOnErrorResponses()
    mockAgent(testApp, { ...agentData, pending_count: 1 })
    mockApprovals(testApp, chat.uuid, [
      409,
      { error: 'ERROR_AGENT_TOOL_APPROVAL_NOT_PENDING', detail: 'Decided.' },
    ])
    const wrapper = await openWaitingReply(
      [approval(1), approval(2)],
      page([prompt, reply('waiting', [approval(1, 'rejected'), approval(2)])])
    )

    await testApp.store.dispatch('application/forceUpdate', {
      application: agent,
      // Another tab's count event already includes the decision.
      data: { pending_count: 1 },
    })
    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()

    expect(
      testApp.store.getters['application/get'](agentData.id).pending_count
    ).toBe(1)
    expect(messageReads()).toHaveLength(2)
    expect(decisions(wrapper)).toEqual(['agent.rejected'])
    expect(testApp.store.state.toast.items).toHaveLength(1)
    expect(headerButtons(wrapper)[1].element.disabled).toBe(false)
  })

  async function updatedElsewhere(listed, count, runId = null) {
    const receivers = {}
    registerRealtimeEvents({
      registerEvent: (type, handler) => (receivers[type] = handler),
    })
    receivers.agent_conversation_activity(
      { store: testApp.store },
      {
        agent_id: agentData.id,
        conversation_uuid: listed.uuid,
        conversation: {
          ...listed,
          run_id: runId,
          pending_approval_count: count,
        },
      }
    )
    await flushPromises()
  }

  test('re-reads the open reply only when another tab changed its pending count', async () => {
    const wrapper = await openWaitingReply(
      [approval(1), approval(2)],
      page([prompt, reply('waiting', [approval(1, 'approved'), approval(2)])])
    )

    await updatedElsewhere(chat, 2)
    expect(messageReads()).toHaveLength(1)

    await updatedElsewhere(chat, 1)
    expect(messageReads()).toHaveLength(2)
    expect(decisions(wrapper)).toEqual(['agent.approved'])
  })

  test('an older successful partial response cannot restore the waiting dot', async () => {
    const decision = deferredReply()
    mockApprovals(testApp, chat.uuid, decision.reply)
    const latest = reply('completed', [
      approval(1, 'approved'),
      approval(2, 'approved'),
    ])
    const wrapper = await openWaitingReply(
      [approval(1), approval(2)],
      page([prompt, latest])
    )
    await itemButtons(items(wrapper)[0]).at(-1).trigger('click')
    await flushPromises()
    await updatedElsewhere(chat, 0)
    expect(waitingDot(wrapper)).toBe(false)

    decision.resolve(
      200,
      reply('waiting', [approval(1, 'approved'), approval(2)])
    )
    await flushPromises()

    expect(decisions(wrapper)).toEqual(['agent.approved', 'agent.approved'])
    expect(waitingDot(wrapper)).toBe(false)
  })

  test('a pause arriving while following the run does not re-read the reply', async () => {
    let started
    mockStartConversation(testApp, ({ data }) => {
      const body = JSON.parse(data)
      started = conversation(body.uuid, body.content, undefined, 5)
      return [
        200,
        {
          conversation: started,
          message: message(body.message_uuid, body.content, { id: 1 }),
          reply: reply('running', [], { runId: 'run-1' }),
        },
      ]
    })
    const wrapper = await mount()
    await sendMessage(wrapper, 'Add the companies')

    await updatedElsewhere(started, 1)

    expect(messageReads()).toHaveLength(0)
    await finish('run-1', reply('waiting', [approval(1)]))
    expect(title(wrapper)).toBe('agent.approvalRequest')
  })

  test('an update from another tab moves the waiting dot of a closed conversation', async () => {
    const other = conversation('conversation-b', 'Conversation B')
    mockConversations(testApp, conversationsPage([chat, other]))
    mockMessages(testApp, chat.uuid, page([prompt]))
    const wrapper = await mount()
    await selectConversation(wrapper, chat.title)
    expect(waitingDot(wrapper)).toBe(false)

    await updatedElsewhere(other, 1)

    expect(waitingDot(wrapper)).toBe(true)
  })

  test('the header lists and decides pending approvals without switching conversations', async () => {
    const idle = conversation('idle', 'Idle')
    const waiting = conversation('waiting', 'Waiting')
    const pending = {
      ...reply('waiting', [approval(1)]),
      conversation: waiting,
    }
    mockConversations(testApp, conversationsPage([idle, waiting]))
    mockMessages(testApp, idle.uuid, page([]))
    const decision = deferredReply()
    mockApprovals(testApp, waiting.uuid, decision.reply)
    testApp.mock
      .onGet('/agent/10/pending-approvals/')
      .replyOnce(200, page([pending]))
      .onGet('/agent/10/pending-approvals/')
      .reply(200, page([]))
    await testApp.store.dispatch('application/forceUpdate', {
      application: agent,
      data: { pending_count: 1 },
    })
    const wrapper = await mount({ stubs: { Teleport: false } })
    await selectConversation(wrapper, 'Idle')
    await wrapper.get('.agent-application__approvals').trigger('click')
    await flushPromises()
    const menu = testApp.body.get('.agent-pending-approvals')
    expect(menu.text()).toContain('Waiting')
    const approve = menu.get('.agent-approval__actions button:last-child')
    await approve.trigger('mousedown')
    await approve.trigger('click')
    await flushPromises()
    expect(menu.find('.agent-approval__saving').exists()).toBe(true)
    decision.resolve(200, reply('running', [approval(1, 'approved')]))
    await flushPromises()
    expect(sentBodies(testApp)).toEqual([
      { decisions: [{ id: 1, approved: true }] },
    ])
    expect(menu.text()).toContain('agent.pendingApprovalsEmpty')
    expect(selected(wrapper).text()).toContain('Idle')
  })

  test.each([false, true])(
    'batch labels stay the same in compact mode (%s)',
    async (compact) => {
      await useEnglishAgentCopy()
      const items = ['create_rows', 'delete_rows'].map((tool, index) => ({
        id: index + 1,
        status: 'pending',
        tool,
        title: tool,
      }))
      const card = await testApp.mount(AgentApprovalCard, {
        props: { items, canAlwaysAllow: true, compact },
        global: { provide: { agentApplication: ref(agent) } },
      })
      const header = card.get('.agent-approval__header')
      expect(header.findAll('button').map((button) => button.text())).toEqual([
        'agent.alwaysAllow',
        'agent.rejectAll',
        'agent.approveAll',
      ])
      expect(
        header.get('.agent-approval__always-allow').attributes('title')
      ).toBe(
        'Approve now and let this agent use Create rows and Delete rows without asking for approval again.'
      )
      expect(card.classes('agent-approval--compact')).toBe(compact)
    }
  )

  test('retries a failed page of approvals and keeps earlier replies', async () => {
    testApp.dontFailOnErrorResponses()
    const url = '/agent/10/pending-approvals/'
    const first = { ...reply('waiting', [approval(1)]), conversation: chat }
    const second = {
      ...reply('waiting', [approval(2)]),
      uuid: 'reply-3',
      conversation: conversation('next', 'Next conversation'),
    }
    testApp.mock
      .onGet(url)
      .replyOnce(200, page([first], 'page=2'))
      .onGet(url)
      .replyOnce(500, {})
      .onGet(url)
      .replyOnce(200, page([first, second]))
    const menu = await testApp.mount(AgentPendingApprovalsContext, {
      props: {
        agent,
        canDecide: true,
        decidingReplies: new Set(),
        decide: vi.fn(),
      },
      global: {
        provide: { agentApplication: ref(agent) },
        stubs: {
          Context: { name: 'Context', template: '<div><slot /></div>' },
        },
      },
    })
    menu.getComponent({ name: 'Context' }).vm.$emit('shown')
    await flushPromises()
    const click = async (label) => {
      await menu
        .findAll('button')
        .find((btn) => btn.text() === label)
        .trigger('click')
      await flushPromises()
    }
    await click('agent.moreApprovals')
    expect(menu.text()).toContain('agent.pendingApprovalsLoadError')
    await click('action.retry')
    expect(menu.findAll('.agent-pending-approvals__reply')).toHaveLength(2)
    expect(menu.text()).toContain('Next conversation')
    expect(
      testApp.mock.history.get
        .filter((r) => r.url === url)
        .map((r) => r.params.page)
    ).toEqual([1, 2, 2])

    // Updating the first page must not drop the second while it reconciles.
    const refreshed = deferredReply()
    testApp.mock
      .onGet(url)
      .replyOnce(200, page([first], 'page=2'))
      .onGet(url)
      .replyOnce(refreshed.reply)
    await menu.setProps({
      agent: { ...agent, pending_count: agent.pending_count + 1 },
    })
    await flushPromises()
    expect(menu.text()).toContain('Next conversation')
    refreshed.resolve(
      200,
      page([
        {
          ...second,
          conversation: conversation('next', 'Renamed conversation'),
        },
      ])
    )
    await flushPromises()
    expect(menu.findAll('.agent-pending-approvals__reply')).toHaveLength(2)
    expect(menu.text()).toContain('Renamed conversation')
  })

  test('a list read started before a decision keeps the decided count', async () => {
    const stale = deferredReply()
    mockConversations(
      testApp,
      conversationsPage([{ ...chat, pending_approval_count: 1 }]),
      stale.reply,
      conversationsPage([{ ...chat, pending_approval_count: 0 }])
    )
    mockMessages(
      testApp,
      chat.uuid,
      page([prompt, reply('waiting', [approval(1)])])
    )
    mockApprovals(
      testApp,
      chat.uuid,
      reply('running', [approval(1, 'approved')], { runId: 'run-2' })
    )
    const wrapper = await mount()
    await selectConversation(wrapper, chat.title)
    testApp.getRegistry().get('chatRunType', 'agent').refreshChat(chat.id)
    await flushPromises()

    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()
    stale.resolve(
      200,
      conversationsPage([{ ...chat, pending_approval_count: 1 }])
    )
    await flushPromises()

    expect(waitingDot(wrapper)).toBe(false)
  })

  test.each([false, true])(
    'reconciles an uncertain decision with committed=%s',
    async (committed) => {
      testApp.dontFailOnErrorResponses()
      const decision = deferredReply()
      mockApprovals(testApp, chat.uuid, decision.reply)
      mockAgent(testApp, {
        ...agentData,
        pending_count: committed ? 2 : 3,
      })
      const wrapper = await openWaitingReply(
        [approval(1), approval(2)],
        page([
          prompt,
          reply('waiting', [
            approval(1, committed ? 'approved' : 'pending'),
            approval(2),
          ]),
        ])
      )
      await testApp.store.dispatch('application/forceUpdate', {
        application: agent,
        data: { pending_count: 3 },
      })
      const pendingCount = () =>
        testApp.store.getters['application/get'](agentData.id).pending_count

      await itemButtons(items(wrapper)[0]).at(-1).trigger('click')
      expect(pendingCount()).toBe(3)
      await flushPromises()
      if (committed) {
        // The exact server count can arrive before the HTTP response is lost.
        await testApp.store.dispatch('application/forceUpdate', {
          application: agent,
          data: { pending_count: 2 },
        })
      }
      decision.resolve(504, { error: 'ERROR_UNKNOWN' })
      await flushPromises()

      expect(pendingCount()).toBe(committed ? 2 : 3)
      const countReads = testApp.mock.history.get.filter(
        ({ url }) => url === '/applications/10/'
      )
      expect(countReads).toHaveLength(1)
      expect(countReads[0].headers['X-Baserow-Realtime-Recovery']).toBe('true')
      expect(messageReads()).toHaveLength(2)
      expect(messageReads().at(-1).headers['X-Baserow-Realtime-Recovery']).toBe(
        'true'
      )
      expect(decisions(wrapper)).toEqual(committed ? ['agent.approved'] : [])
    }
  )

  test('keeps the last count if an uncertain decision cannot refresh the application', async () => {
    testApp.dontFailOnErrorResponses()
    mockApprovals(testApp, chat.uuid, [504, { error: 'ERROR_UNKNOWN' }])
    mockAgent(testApp, [503, { error: 'ERROR_UNKNOWN' }])
    const wrapper = await openWaitingReply([approval(1)])
    await testApp.store.dispatch('application/forceUpdate', {
      application: agent,
      data: { pending_count: 2 },
    })

    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()

    expect(agent.pending_count).toBe(2)
    expect(headerButtons(wrapper)[1].element.disabled).toBe(false)
    expect(
      testApp.mock.history.get.filter(({ url }) => url === '/applications/10/')
    ).toHaveLength(1)
  })

  test('a failed always-allow response reconciles configuration as well as approvals', async () => {
    testApp.dontFailOnErrorResponses()
    mockApprovals(testApp, chat.uuid, [504, { error: 'ERROR_UNKNOWN' }])
    const wrapper = await openWaitingReply(
      [approval(1)],
      page([prompt, reply('completed', [approval(1, 'approved')])])
    )
    const reads = configurationReads()
    await alwaysAllow(wrapper).trigger('click')
    await flushPromises()

    expect(configurationReads()).toBe(reads + 1)
    const refresh = testApp.mock.history.get
      .filter(({ url }) => url === '/agent/10/configuration/')
      .at(-1)
    expect(refresh.headers['X-Baserow-Realtime-Recovery']).toBe('true')
    expect(decisions(wrapper)).toEqual(['agent.approved'])
    expect(waitingDot(wrapper)).toBe(false)
  })

  test('a busy workspace keeps the step pending with the agent copy', async () => {
    testApp.dontFailOnErrorResponses()
    mockApprovals(testApp, chat.uuid, [
      429,
      { error: 'ERROR_AGENT_BUSY', detail: 'Busy.' },
    ])
    const wrapper = await openWaitingReply([approval(1)])

    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()

    expect(
      testApp.store.state.toast.items.map(({ title, message }) => [
        title,
        message,
      ])
    ).toEqual([['clientHandler.notCompletedTitle', 'agent.agentsBusy']])
    expect(title(wrapper)).toBe('agent.approvalRequest')
  })

  test('a decision moves focus on and announces its outcome', async () => {
    mockApprovals(
      testApp,
      chat.uuid,
      reply('waiting', [approval(1, 'approved'), approval(2)]),
      reply('running', [approval(1, 'approved'), approval(2, 'approved')], {
        runId: 'run-2',
      })
    )
    const wrapper = await openWaitingReply([approval(1), approval(2)])
    const approveFirst = itemButtons(items(wrapper)[0]).at(-1)

    approveFirst.element.focus()
    await approveFirst.trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(
      itemButtons(items(wrapper)[1]).at(-1).element
    )
    expect(announcement(wrapper)).toBe('agent.approved')

    await headerButtons(wrapper)[1].trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(card(wrapper).element)
    expect(announcement(wrapper)).toBe('agent.approved')
  })

  test('a message sent while another tab paused the reply shows the approval', async () => {
    testApp.dontFailOnErrorResponses()
    mockSendMessage(testApp, chat.uuid, [
      409,
      { error: 'ERROR_AGENT_CONVERSATION_WAITING_FOR_APPROVAL' },
    ])
    mockConversations(testApp, conversationsPage([chat]))
    mockMessages(
      testApp,
      chat.uuid,
      page([prompt]),
      page([prompt, reply('waiting', [approval(1)])])
    )
    const wrapper = await mount()
    await selectConversation(wrapper, chat.title)

    await sendMessage(wrapper, 'Next')

    expect(wrapper.get('#agent-chat-send-error').text()).toBe(
      'agent.conversationWaitingForApproval'
    )
    expect(title(wrapper)).toBe('agent.approvalRequest')
    expect(composer(wrapper).element.disabled).toBe(true)
    expect(composer(wrapper).element.readOnly).toBe(false)
  })

  test('approval permission is independent of sending', async () => {
    allowed.value = (operation) =>
      operation !== 'agent_application.create_message'
    const wrapper = await openWaitingReply([approval(1)])

    expect(composerExists(wrapper)).toBe(false)
    expect(
      headerButtons(wrapper).map((button) => button.element.disabled)
    ).toEqual([false, false])
  })
})
