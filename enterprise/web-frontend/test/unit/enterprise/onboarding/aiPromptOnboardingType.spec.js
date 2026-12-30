import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import AssistantOnboardingMessage from '@baserow_enterprise/components/assistant/AssistantOnboardingMessage'
import { AIPromptOnboardingType } from '@baserow_enterprise/onboardingTypes'
import {
  getOnboardingRunId,
  getStoredPanelOpen,
} from '@baserow_enterprise/utils/assistantTabStorage'
import {
  acceptRecord,
  applySnapshot,
  createRunsTestApp,
  destroyRunsTestApp,
  runRecord,
} from '../assistantRunHelpers'

const workspace = { id: 3 }
const data = { ai_prompt: { prompt: 'A CRM', industry: 'Sales', team: 'Ops' } }
const table = { type: 'database-table', database_id: 4, table_id: 5 }

describe('AIPromptOnboardingType', () => {
  let testApp, app, store, step, responses, start

  beforeEach(() => {
    testApp = createRunsTestApp()
    store = testApp.store
    start = { outcome: 'accepted', runId: 'run-1' }
    const dispatch = store.dispatch.bind(store)
    vi.spyOn(store, 'dispatch').mockImplementation(async (action, ...args) => {
      if (action === 'workspace/select') return
      if (action !== 'assistant/startRun') return dispatch(action, ...args)
      const id = await dispatch('assistant/createChat')
      store.commit('assistant/UPDATE_CHAT', { id, updates: { chatId: 7 } })
      await dispatch('chatRuns/follow', {
        runId: 'run-1',
        runType: 'assistant',
        chatId: 7,
        attach: false,
      })
      return start
    })
    app = {
      $i18n: { t: (key) => key },
      $store: store,
      $registry: testApp.getRegistry(),
      $bus: { $emit: vi.fn() },
      hooks: { hookOnce: (name, callback) => callback() },
    }
    step = new AIPromptOnboardingType({ app })
    responses = { database: { workspace } }
  })

  afterEach(() => destroyRunsTestApp(testApp))

  const complete = async () => {
    responses.ai_prompt = await step.complete(data, responses, vi.fn())
  }

  test('remembers the run for a reload as soon as Kuma accepted the message', async () => {
    await complete()

    expect(getStoredPanelOpen()).toBe(true)
    expect(getOnboardingRunId()).toBe('run-1')
  })

  test("shows Kuma's reasoning until the run is done, then opens its table", async () => {
    await complete()
    const callback = vi.fn()
    let ready = false
    const waiting = step
      .waitUntilReady(data, responses, callback)
      .then(() => (ready = true))
    const screen = await testApp.mount(callback.mock.calls[0][1])
    expect(callback).toHaveBeenCalledWith(null, AssistantOnboardingMessage)

    await acceptRecord(
      store,
      runRecord('ai/reasoning', { content: 'Planning the CRM tables' })
    )
    await flushPromises()
    expect(screen.text()).toContain('Planning the CRM tables')
    expect(ready).toBe(false)

    await acceptRecord(store, runRecord('ai/message', { content: 'All set' }))
    await flushPromises()
    expect(screen.text()).toContain('Planning the CRM tables')

    await applySnapshot(store, {
      status: 'completed',
      message: { id: 9, content: 'Done', onboarding_target: table },
    })
    await waiting

    expect(step.getCompletedRoute(data, responses)).toEqual({
      name: 'database-table',
      params: { databaseId: 4, tableId: 5 },
    })
    await flushPromises()
    expect(app.$bus.$emit).toHaveBeenCalledWith('toggle-right-sidebar', true)
    expect(getOnboardingRunId()).toBeNull()
  })

  test('opens the workspace when the run ended without a table', async () => {
    await complete()
    const waiting = step.waitUntilReady(data, responses, vi.fn())
    await applySnapshot(store, {
      status: 'failed',
      message: { id: 9, content: 'Something went wrong' },
    })
    await waiting

    expect(step.getCompletedRoute(data, responses)).toEqual({
      name: 'workspace',
      params: { workspaceId: 3 },
    })
  })

  test('fails when Kuma did not accept the message', async () => {
    start = { outcome: 'failed', runId: null }

    await expect(complete()).rejects.toThrow()
    expect(getOnboardingRunId()).toBeNull()
  })
})
