import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { useNuxtApp } from '#app'
import { afterEach, expect, test, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'

import FormulaInputField from '@baserow/modules/core/components/formula/FormulaInputField'
import KumaContextButton from '@baserow_enterprise/components/assistant/KumaContextButton'

const { runAction } = vi.hoisted(() => ({ runAction: vi.fn() }))
vi.mock('@baserow_enterprise/services/assistant', () => ({
  default: () => ({ runAction }),
}))
vi.mock('@baserow_enterprise/utils/assistant', async (importOriginal) => ({
  ...(await importOriginal()),
  isAssistantAvailable: () => true,
}))

let wrapper
afterEach(() => {
  wrapper?.unmount()
  runAction.mockReset()
  vi.restoreAllMocks()
})

async function mount({
  enabled = true,
  blockedMessage = '',
  action = 'draft_service_filters',
  sourceId,
} = {}) {
  const draft = ref('1')
  const host = defineComponent({
    setup() {
      return () =>
        h('div', [
          h(KumaContextButton, {
            enabled,
            triggerLabel: 'Edit filters with Kuma',
            blockedMessage,
            workspace: { id: 5 },
            title: 'Data source filters',
            label: 'Total',
            placeholder: 'Which rows should appear?',
            action,
            parameters: {
              table_id: 7,
              draft: draft.value,
              ...(sourceId ? { id: sourceId } : {}),
            },
            onCompleted: (result) => {
              draft.value = result.draft
            },
          }),
        ])
    },
  })
  wrapper = await mountSuspended(host, {
    global: { stubs: { Teleport: false } },
  })
  return draft
}

async function open({ sidebar = false } = {}) {
  await wrapper.get('.kuma-context-button').trigger('click')
  if (sidebar)
    await wrapper
      .get('.assistant-editor__actions .button-text')
      .trigger('click')
  await flushPromises()
  return wrapper.get('textarea')
}

test('only shows an accessible icon until the editor is attached', async () => {
  await mount()
  const button = wrapper.get('.kuma-context-button')
  expect(button.attributes('aria-label')).toBe('Edit filters with Kuma')
  expect(button.text()).toBe('')
  expect(wrapper.find('textarea').exists()).toBe(false)
  const input = await open()
  expect(input.element.value).toBe('')
  expect(wrapper.get('.assistant-editor--inline').exists()).toBe(true)
  expect(
    wrapper.get('.assistant-editor__actions .button').element.disabled
  ).toBe(true)
  await input.trigger('keydown', { key: 'Enter' })
  expect(runAction).not.toHaveBeenCalled()
  expect(button.attributes('aria-pressed')).toBe('true')
  await wrapper.get('.assistant-editor__actions .button-text').trigger('click')
  expect(wrapper.get('.assistant-editor__chip').text()).toContain(
    'Data source filters · Total'
  )
  await wrapper.get('.assistant-editor__chip button').trigger('click')
  expect(wrapper.find('textarea').exists()).toBe(false)
})

test('sends the latest local draft and workspace on each revision', async () => {
  const draft = await mount()
  const input = await open()
  runAction.mockResolvedValue({
    summary: 'Updated the field draft.',
    result: { draft: '2' },
  })
  await input.setValue(' Double it ')
  await input.trigger('keydown', { key: 'Enter', shiftKey: true })
  expect(runAction).not.toHaveBeenCalled()
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(draft.value).toBe('2')
  expect(wrapper.get('[role=log]').text()).toContain('Updated the field draft.')
  expect(wrapper.get('[role=log]').text()).not.toContain(draft.value)
  await input.setValue('Double it again')
  await wrapper.get('.assistant-editor__actions .button').trigger('click')
  await flushPromises()
  const chatUuid = runAction.mock.calls[0][4]
  expect(chatUuid).toEqual(expect.any(String))
  expect(runAction.mock.calls).toEqual([
    [
      'draft_service_filters',
      'Double it',
      { table_id: 7, draft: '1' },
      5,
      chatUuid,
    ],
    [
      'draft_service_filters',
      'Double it again',
      { table_id: 7, draft: '2' },
      5,
      chatUuid,
    ],
  ])
})

test.each([11, 12, undefined])(
  'only reattaches saved history to its original data source (%s)',
  async (sourceId) => {
    await mount({ sourceId })
    const store = useNuxtApp().$store
    const id = '22222222-2222-4222-8222-222222222222'
    store.commit('assistant/SET_CHATS', [
      {
        uuid: id,
        title: 'Total',
        editor_context: {
          action: 'draft_service_filters',
          location: { workspace: { id: 5 } },
          target: { table_id: 7, id: 11 },
        },
      },
    ])
    store.commit('assistant/SET_CURRENT_CHAT_ID', id)
    store.commit('assistant/SET_MESSAGES', [
      { role: 'human', content: 'Double it' },
    ])
    try {
      const input = await open({ sidebar: true })
      const original = sourceId === 11
      expect(useNuxtApp().$kumaEditor.target.value.chatUuid === id).toBe(
        original
      )
      expect(wrapper.text().includes('Double it')).toBe(original)
      expect(input.element.value).toBe('')
    } finally {
      store.commit('assistant/SET_CURRENT_CHAT_ID', null)
      store.commit('assistant/SET_CHATS', [])
      store.commit('assistant/CLEAR_MESSAGES')
    }
  }
)

test.each(['edit', 'detach'])(
  'preserves the draft after a concurrent %s',
  async (change) => {
    const draft = await mount()
    let finish
    runAction.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve
        })
    )
    const input = await open()
    await input.setValue('Replace it')
    await input.trigger('keydown', { key: 'Enter' })
    if (change === 'edit') draft.value = '3'
    else await wrapper.get('.kuma-context-button').trigger('click')
    await flushPromises()
    finish({ result: { draft: '99' } })
    await flushPromises()
    expect(draft.value).toBe(change === 'edit' ? '3' : '1')
    if (change === 'edit') {
      expect(wrapper.get('[role=status]').text()).toContain(
        'kumaPrompt.draftChanged'
      )
      expect(input.element.value).toBe('Replace it')
      await wrapper
        .get('.assistant-editor__actions .button-text')
        .trigger('click')
      expect(wrapper.find('.chat-message--own').exists()).toBe(false)
    }
  }
)

test('shows the reason a request is blocked', async () => {
  await mount({ blockedMessage: 'Save first.' })
  const input = await open()
  await input.setValue('Change it')
  expect(wrapper.get('[role=status]').text()).toBe('Save first.')
  expect(
    wrapper.get('.assistant-editor__actions .button').element.disabled
  ).toBe(true)
  await input.trigger('keydown', { key: 'Enter' })
  expect(runAction).not.toHaveBeenCalled()
})

test('hides a disabled entry point', async () => {
  await mount({ enabled: false })
  expect(wrapper.find('button').exists()).toBe(false)
})

test('puts Copy and a guarded Undo on the filter reply that made the change', async () => {
  await mount({ action: 'update_service_filters' })
  const input = await open({ sidebar: true })
  const store = useNuxtApp().$store
  const dispatch = vi.spyOn(store, 'dispatch').mockResolvedValue('SUCCESS')
  const group = '22222222-2222-4222-8222-222222222222'
  const writeText = vi.fn().mockResolvedValue(undefined)
  vi.stubGlobal('navigator', { clipboard: { writeText } })
  try {
    runAction.mockResolvedValue({
      changed: true,
      result: {},
      summary: 'Added a filter.',
      actionGroupId: group,
    })
    await input.setValue('Only open tasks')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    const reply = wrapper.get('.chat-message:not(.chat-message--own)')
    const footer = reply.get('.chat-message__footer')
    await footer.get('button[aria-label="action.copy"]').trigger('click')
    expect(writeText).toHaveBeenCalledWith('Added a filter.')
    await footer.get('button:has(.iconoir-undo)').trigger('click')
    expect(dispatch).toHaveBeenCalledWith('undoRedo/undo', {
      showLoadingToast: true,
      expectedActionGroupId: group,
    })
    expect(wrapper.find('.iconoir-undo').exists()).toBe(false)
    runAction.mockResolvedValue({
      changed: false,
      result: {},
      summary: 'Already set.',
      actionGroupId: group,
    })
    await input.setValue('Only open tasks again')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(
      wrapper.findAll('.chat-message:not(.chat-message--own) .iconoir-copy')
    ).toHaveLength(2)
    expect(wrapper.find('.iconoir-undo').exists()).toBe(false)
  } finally {
    vi.unstubAllGlobals()
  }
})

test('undo restores the prior draft and the entry button closes the sidebar', async () => {
  const draft = await mount()
  const input = await open({ sidebar: true })
  runAction.mockResolvedValue({
    summary: 'Updated the field draft.',
    result: { draft: '2' },
  })
  await input.setValue('Double it')
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  await wrapper.get('button:has(.iconoir-undo)').trigger('click')
  expect(draft.value).toBe('1')
  await wrapper.get('.kuma-context-button').trigger('click')
  expect(wrapper.find('textarea').exists()).toBe(false)
})

test('retrying a failed follow-up keeps the last reply and records the question once', async () => {
  await mount()
  const input = await open()
  runAction.mockResolvedValueOnce({
    summary: 'Updated the field draft.',
    result: { draft: '2' },
  })
  await input.setValue('Double it')
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  runAction.mockRejectedValueOnce({
    handler: { handled: vi.fn(), getMessage: () => ({ message: 'Try again' }) },
  })
  await input.setValue('Double it again')
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(input.element.value).toBe('Double it again')
  expect(wrapper.get('[role=log]').text()).toContain('Updated the field draft.')
  runAction.mockResolvedValueOnce({
    summary: 'Revised the field draft.',
    result: { draft: '4' },
  })
  await input.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  await wrapper.get('.assistant-editor__actions .button-text').trigger('click')
  expect(
    wrapper
      .findAll('.chat-message--own .chat-message__bubble')
      .map((turn) => turn.text())
  ).toEqual(['Double it', 'Double it again'])
})

test('the runtime input applies a formula and restores its previous expression and mode on undo', async () => {
  const app = useNuxtApp()
  const workspace = { id: 351, name: 'Studio' }
  const previous = app.$store.getters['workspace/getSelected']
  app.$store.commit('workspace/ADD_ITEM', workspace)
  app.$store.commit('workspace/SET_SELECTED', workspace)
  const value = ref("'hello'")
  const mode = ref('simple')
  const disabled = ref(false)
  const host = defineComponent({
    setup: () => () =>
      h(FormulaInputField, {
        value: value.value,
        mode: mode.value,
        disabled: disabled.value,
        nodesHierarchy: [
          {
            type: 'data',
            nodes: [
              {
                identifier: 'page_parameter',
                name: 'Page',
                nodes: [
                  {
                    identifier: 'name',
                    name: 'Name',
                    type: 'string',
                    value: 'sample value',
                  },
                ],
              },
            ],
          },
        ],
        onInput: (v) => {
          value.value = v
        },
        'onUpdate:mode': (v) => {
          mode.value = v
        },
      }),
  })
  try {
    wrapper = await mountSuspended(host, {
      global: { stubs: { Teleport: false } },
    })
    const input = await open()
    expect(wrapper.get('.assistant-editor__suggestions button').exists()).toBe(
      true
    )
    runAction.mockResolvedValue({
      summary: 'Updated the formula.',
      result: { draft: { formula: 'today()', mode: 'advanced' } },
    })
    await input.setValue('Show today')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(runAction).toHaveBeenCalledWith(
      'generate_runtime_formula',
      'Show today',
      {
        workspace_id: workspace.id,
        draft: { formula: "'hello'", mode: 'simple' },
        allow_advanced: true,
        references: [
          { path: 'page_parameter.name', name: 'Page / Name', type: 'string' },
        ],
      },
      workspace.id,
      expect.any(String)
    )
    expect(mode.value).toBe('advanced')
    expect(wrapper.get('.ProseMirror').text()).toContain('today')
    await wrapper.get('button:has(.iconoir-undo)').trigger('click')
    await flushPromises()
    expect(mode.value).toBe('simple')
    expect(value.value).toBe("'hello'")
    expect(wrapper.get('.ProseMirror').text()).toContain('hello')
    disabled.value = true
    await flushPromises()
    expect(wrapper.find('.kuma-context-button').exists()).toBe(false)
  } finally {
    if (previous?.id) app.$store.commit('workspace/SET_SELECTED', previous)
    else app.$store.commit('workspace/UNSELECT')
    app.$store.commit('workspace/DELETE_ITEM', workspace.id)
  }
})
