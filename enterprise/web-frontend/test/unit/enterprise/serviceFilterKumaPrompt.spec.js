import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { ref } from 'vue'
import { useNuxtApp } from '#app'

import ServiceFilterKumaPrompt from '@baserow_enterprise/components/assistant/ServiceFilterKumaPrompt'

const { runAction } = vi.hoisted(() => ({ runAction: vi.fn() }))
vi.mock('@baserow_enterprise/services/assistant', () => ({
  default: () => ({ runAction }),
}))

vi.mock('vuex', async (importOriginal) => ({
  ...(await importOriginal()),
  useStore: () => ({
    getters: { 'workspace/getSelected': { id: 1 } },
    dispatch: vi.fn(),
  }),
}))

vi.mock('@baserow_enterprise/utils/assistant', () => ({
  isAssistantAvailable: () => true,
}))

let mounted
afterEach(() => {
  mounted?.unmount()
  runAction.mockReset()
})

async function mount({
  target = { kind: 'automation_node', id: 12 },
  unsavedChanges = ref(false),
  unsavedTableChange = ref(false),
  selectedTableId = ref(null),
  draft = ref({ filters: [], filter_groups: [], filter_type: 'AND' }),
  fields = [],
} = {}) {
  const serviceFilters = {
    hasUnsavedChanges: () => unsavedChanges.value,
    hasUnsavedTableChange: () => unsavedTableChange.value,
    getSelectedTableId: () => selectedTableId.value,
  }
  const filterForm = {
    setFrozen: vi.fn(),
    highlightChangesSince: vi.fn(),
    getFields: () => fields,
    getDraft: () => draft.value,
    applyDraft: (value) => {
      draft.value = value
    },
  }
  const wrapper = await mountSuspended(ServiceFilterKumaPrompt, {
    global: {
      stubs: { Teleport: false },
      provide: {
        serviceFilterTarget: target,
        serviceFilters,
        serviceFilterForm: filterForm,
      },
    },
  })
  mounted = wrapper
  return { wrapper, filterForm }
}

async function openAutomationChat(wrapper) {
  await wrapper.get('.kuma-context-button').trigger('click')
  expect(useNuxtApp().$kumaEditor.target.value).toBeNull()
  await wrapper.get('.assistant-editor__actions .button-text').trigger('click')
}

describe('service filter sidebar context', () => {
  test('requires a saved service target', async () => {
    const { wrapper } = await mount({ target: null })
    expect(wrapper.find('button').exists()).toBe(false)
  })

  test('binds the service and selected table and releases the form when closed', async () => {
    const { wrapper, filterForm } = await mount({ selectedTableId: ref(7) })
    await openAutomationChat(wrapper)
    const { target } = useNuxtApp().$kumaEditor
    expect(target.value.action).toBe('update_service_filters')
    expect(target.value.parameters).toEqual({
      kind: 'automation_node',
      id: 12,
      table_id: 7,
    })
    target.value.busy(true)
    expect(filterForm.setFrozen).toHaveBeenLastCalledWith(true)
    wrapper.unmount()
    mounted = null
    expect(filterForm.setFrozen).toHaveBeenLastCalledWith(false)
    expect(target.value).toBeNull()
  })

  test('detaches the conversation when the selected table changes', async () => {
    const selectedTableId = ref(7)
    const { wrapper } = await mount({ selectedTableId })
    await openAutomationChat(wrapper)
    const { target } = useNuxtApp().$kumaEditor
    const chat = target.value.chatUuid
    selectedTableId.value = 8
    await flushPromises()
    expect(target.value).toBeNull()
    await openAutomationChat(wrapper)
    expect(target.value.chatUuid).not.toBe(chat)
    expect(target.value.parameters.table_id).toBe(8)
  })

  test('exposes unsaved changes and invalidates undo after manual edits', async () => {
    const unsavedChanges = ref(false)
    const unsavedTableChange = ref(false)
    const { wrapper } = await mount({ unsavedChanges, unsavedTableChange })
    await openAutomationChat(wrapper)
    const { target } = useNuxtApp().$kumaEditor
    target.value.undoGroup.value = 'group-id'
    unsavedChanges.value = true
    await flushPromises()
    expect(target.value.blockedMessage).toBe(
      'serviceFilterKumaPrompt.unsavedChanges'
    )
    expect(target.value.undoGroup.value).toBeNull()
    unsavedTableChange.value = true
    await flushPromises()
    expect(target.value.blockedMessage).toBe(
      'serviceFilterKumaPrompt.unsavedTable'
    )
  })
})

test('builder chips edit a draft and keep the thread, unsent input and undo on handoff', async () => {
  const saved = {
    id: 15,
    order: 1,
    field: 7,
    type: 'not_empty',
    group: null,
    value: { mode: 'raw', formula: '' },
  }
  const initial = { filters: [saved], filter_groups: [], filter_type: 'AND' }
  const draft = ref(initial)
  const { wrapper, filterForm } = await mount({
    target: { kind: 'builder_data_source', id: 12 },
    draft,
    selectedTableId: ref(7),
    fields: [{ id: 4, name: 'Done', type: 'boolean' }],
    unsavedChanges: ref(true),
  })
  const trigger = wrapper.get('.kuma-context-button')
  expect(trigger.text()).toBe('kumaInlinePrompt.create')
  await trigger.trigger('mouseenter')
  expect(document.querySelector('.tooltip')).toBeNull()
  await trigger.trigger('click')
  expect(useNuxtApp().$kumaEditor.target.value).toBeNull()
  expect(runAction).not.toHaveBeenCalled()
  const changed = {
    ...initial,
    filters: [
      { ...saved, id: '15' },
      {
        id: 'one',
        field: 4,
        type: 'boolean',
        group: null,
        value: { mode: 'raw', formula: '1' },
      },
    ],
  }
  runAction.mockResolvedValue({
    summary: 'Filtered on Done',
    result: { draft: changed },
  })
  await wrapper.get('textarea').setValue('one more thing')
  await wrapper.get('.assistant-editor__suggestions button').trigger('click')
  await flushPromises()
  expect(draft.value.filters).toEqual([saved, changed.filters[1]])
  expect(filterForm.highlightChangesSince.mock.calls).toEqual([
    [null],
    [initial.filters],
  ])
  expect(wrapper.text()).toContain('Filtered on Done')
  expect(wrapper.find('.assistant-editor__suggestions button').exists()).toBe(
    false
  )
  expect(wrapper.get('textarea').element.value).toBe('one more thing')
  const [, prompt, parameters, , chatUuid] = runAction.mock.calls[0]
  expect(parameters.draft).toEqual(initial)
  const panel = document.createElement('div')
  document.body.appendChild(panel)
  useNuxtApp().$kumaEditor.panel.value = panel
  await wrapper.get('.assistant-editor__actions .button-text').trigger('click')
  await flushPromises()
  expect(useNuxtApp().$kumaEditor.target.value.chatUuid).toBe(chatUuid)
  expect(panel.querySelector('[role=log]').textContent).toContain(prompt)
  expect(panel.querySelector('textarea').value).toBe('one more thing')
  expect(wrapper.get('.kuma-context-button').text()).toContain(
    'kumaInlinePrompt.continuing'
  )
  panel.querySelector('button:has(.iconoir-undo)').click()
  await flushPromises()
  expect(draft.value).toEqual(initial)
  expect(filterForm.highlightChangesSince).toHaveBeenLastCalledWith(null)
  expect(runAction).toHaveBeenCalledTimes(1)
  useNuxtApp().$kumaEditor.panel.value = null
  panel.remove()
})

test('dashboard starts inline and uses the live action without a draft', async () => {
  const { wrapper } = await mount({
    target: { kind: 'dashboard_data_source', id: 8 },
  })
  const trigger = wrapper.get('.kuma-context-button')
  expect(trigger.text()).toBe('')
  expect(trigger.attributes('aria-label')).toBe('kumaInlinePrompt.create')
  await trigger.trigger('mouseenter')
  expect(document.querySelector('.tooltip')?.textContent).toBe(
    trigger.attributes('aria-label')
  )
  await trigger.trigger('click')
  runAction.mockResolvedValue({
    changed: true,
    summary: 'Done',
    result: {},
    actionGroupId: 'group',
  })
  await wrapper.get('textarea').setValue('Done tasks')
  await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(runAction.mock.calls[0][2]).toEqual({
    kind: 'dashboard_data_source',
    id: 8,
    table_id: null,
  })
  expect(wrapper.get('button:has(.iconoir-undo)').exists()).toBe(true)
})
