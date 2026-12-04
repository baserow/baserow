import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { computed, ref } from 'vue'

import ServiceFilterKumaPrompt from '@baserow_enterprise/components/assistant/ServiceFilterKumaPrompt'

// The prompt itself is tested with `KumaInlinePrompt`. These tests cover what the
// filter form adds: the target, its suggestions, the unsaved changes and freezing.
const mocks = vi.hoisted(() => ({
  runAction: null,
  dispatch: vi.fn(),
  runningFilters: [],
}))

vi.mock('vuex', async (importOriginal) => ({
  ...(await importOriginal()),
  useStore: () => ({
    getters: {
      'workspace/getSelected': { id: 1 },
      'assistant/runningServiceFilters': mocks.runningFilters,
    },
    dispatch: mocks.dispatch,
  }),
}))

vi.mock('@baserow_enterprise/utils/assistant', async (importOriginal) => ({
  ...(await importOriginal()),
  isAssistantAvailable: () => true,
}))

vi.mock('@baserow_enterprise/services/assistant', () => ({
  default: () => ({ runAction: mocks.runAction }),
}))

async function mount({
  target = { kind: 'builder_data_source', id: 12 },
  unsavedChanges = ref(false),
  unsavedTableChange = ref(false),
  unsavedTableId = null,
  draft = ref({ filters: [], filter_groups: [], filter_type: 'AND' }),
} = {}) {
  const serviceFilters = {
    hasUnsavedChanges: () => unsavedChanges.value,
    hasUnsavedTableChange: () => unsavedTableChange.value,
    getSelectedTableId: () => unsavedTableId,
  }
  const filterForm = {
    setFrozen: vi.fn(),
    getFields: () => [
      {
        id: 2,
        name: 'Status',
        type: 'single_select',
        select_options: [{ value: 'Open' }],
      },
    ],
    getDraft: () => draft.value,
    applyDraft: (value) => {
      draft.value = value
    },
  }
  const wrapper = await mountSuspended(ServiceFilterKumaPrompt, {
    global: {
      provide: {
        serviceFilterTarget: target,
        serviceFilters,
        serviceFilterForm: filterForm,
      },
    },
  })
  return { wrapper, filterForm }
}

async function openAndType(wrapper, text) {
  await wrapper.find('.kuma-inline-prompt__link').trigger('click')
  await wrapper.find('textarea').setValue(text)
}

async function send(wrapper, text) {
  await openAndType(wrapper, text)
  await wrapper
    .find('.kuma-inline-prompt__actions button:last-child')
    .trigger('click')
  await flushPromises()
}

function warning(wrapper) {
  return wrapper.find('.kuma-inline-prompt__notice--warning')
}

describe('ServiceFilterKumaPrompt', () => {
  afterEach(() => {
    mocks.runAction = null
    mocks.runningFilters = []
  })

  test('renders nothing without a data source or node to filter', async () => {
    const { wrapper } = await mount({ target: null })

    expect(wrapper.find('.kuma-inline-prompt').exists()).toBe(false)
  })

  test('offers examples from the fields and hands off the unsent draft and target', async () => {
    const { wrapper, filterForm } = await mount({
      target: computed(() => ({
        kind: 'automation_node',
        id: 3,
        name: 'Find orders',
      })),
    })
    await openAndType(wrapper, 'Only open orders')
    expect(wrapper.find('.kuma-inline-prompt__suggestion').text()).toBe(
      'fieldSuggestions.isOption'
    )
    await wrapper
      .find('.kuma-inline-prompt__footer .button-text')
      .trigger('click')
    expect(mocks.dispatch).toHaveBeenCalledWith('assistant/setPendingPrompt', {
      workspaceId: 1,
      suggestions: expect.arrayContaining(['fieldSuggestions.isOption']),
      serviceFilter: {
        kind: 'automation_node',
        id: 3,
        name: 'Find orders',
        table_id: null,
      },
      draft: 'Only open orders',
    })
    expect(filterForm.setFrozen).not.toHaveBeenCalled()
  })

  test('shows chat progress only on the matching saved filter editor', async () => {
    const target = { kind: 'dashboard_data_source', id: 12 }
    mocks.runningFilters = [{ ...target, table_id: 5 }]
    const { wrapper } = await mount({ target, unsavedTableId: 5 })
    const otherTable = await mount({ target, unsavedTableId: 6 })
    const otherKind = await mount({
      target: { ...target, kind: 'automation_node' },
      unsavedTableId: 5,
    })
    expect(wrapper.get('[role=status]').text()).toBe(
      'kumaInlinePrompt.chatWorking'
    )
    expect(otherTable.wrapper.find('[role=status]').exists()).toBe(false)
    expect(otherKind.wrapper.find('[role=status]').exists()).toBe(false)
  })

  test('asks Kuma to change the filters of the target', async () => {
    mocks.runAction = vi.fn(async () => ({
      changed: true,
      summary: 'Added a filter on Name.',
    }))
    const { wrapper, filterForm } = await mount({
      target: { kind: 'automation_node', id: 12 },
    })

    await send(wrapper, 'Name is the ID page parameter')

    expect(mocks.runAction).toHaveBeenCalledWith(
      'update_service_filters',
      'Name is the ID page parameter',
      { kind: 'automation_node', id: 12, table_id: null }
    )
    // Frozen while the request was written and sent, then released.
    expect(filterForm.setFrozen.mock.calls).toEqual([[true], [false]])
    expect(wrapper.find('.kuma-inline-prompt__done').text()).toContain(
      'Added a filter on Name.'
    )
  })

  test('sends the table picked for a data source without one', async () => {
    mocks.runAction = vi.fn(async () => ({
      changed: true,
      summary: 'Added a filter.',
    }))
    const { wrapper } = await mount({
      unsavedTableId: 7,
      target: { kind: 'automation_node', id: 12 },
    })

    await send(wrapper, 'only done tasks')

    expect(mocks.runAction).toHaveBeenCalledWith(
      'update_service_filters',
      'only done tasks',
      { kind: 'automation_node', id: 12, table_id: 7 }
    )
  })

  test('asks to save unsaved filter changes first', async () => {
    const { wrapper } = await mount({
      unsavedChanges: ref(true),
      target: { kind: 'dashboard_data_source', id: 12 },
    })
    await openAndType(wrapper, 'only done tasks')

    expect(warning(wrapper).text()).toBe(
      'serviceFilterKumaPrompt.unsavedChanges'
    )
  })

  test('asks to save another table first', async () => {
    // Picking another table resets the filters too: the table is what matters.
    const { wrapper } = await mount({
      unsavedChanges: ref(true),
      unsavedTableChange: ref(true),
    })
    await openAndType(wrapper, 'only done tasks')

    expect(warning(wrapper).text()).toBe('serviceFilterKumaPrompt.unsavedTable')
  })

  test('drops the undo once the filters are edited again', async () => {
    mocks.runAction = vi.fn(async () => ({
      changed: true,
      summary: 'Added a filter.',
    }))
    const unsavedChanges = ref(false)
    const { wrapper } = await mount({
      unsavedChanges,
      target: { kind: 'dashboard_data_source', id: 12 },
    })
    await send(wrapper, 'only done tasks')
    expect(wrapper.find('.kuma-inline-prompt__done').exists()).toBe(true)

    // The user edits a filter: undo would now revert their edit, not Kuma's.
    unsavedChanges.value = true
    await flushPromises()

    expect(wrapper.find('.kuma-inline-prompt__done').exists()).toBe(false)
  })

  test('releases the filters when unmounted', async () => {
    const { wrapper, filterForm } = await mount()
    await wrapper.find('.kuma-inline-prompt__link').trigger('click')

    wrapper.unmount()

    expect(filterForm.setFrozen).toHaveBeenLastCalledWith(false)
  })
})

test('applies a Builder draft, sends the latest draft on follow-up and guards undo', async () => {
  const initial = { filters: [], filter_groups: [], filter_type: 'AND' }
  const draft = ref(initial)
  const { wrapper } = await mount({ draft, unsavedChanges: ref(true) })
  const updated = { ...initial, filter_type: 'OR' }
  mocks.runAction = vi.fn().mockResolvedValue({
    changed: false,
    summary: 'Match any.',
    result: { draft: updated },
  })
  await send(wrapper, 'Match any condition')
  expect(draft.value).toEqual(updated)
  const undo = wrapper.get('[role=log] button')
  await undo.trigger('click')
  expect(draft.value).toEqual(initial)
  await wrapper.get('textarea').setValue('Try again')
  await wrapper.get('textarea').trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(mocks.runAction).toHaveBeenLastCalledWith(
    'draft_service_filters',
    'Try again',
    expect.objectContaining({
      draft: initial,
      previous_turns: [
        { message: 'Match any condition', summary: 'Match any.' },
      ],
    })
  )
  draft.value = { ...updated, filters: [{ id: 'manual', field: 2 }] }
  await flushPromises()
  expect(wrapper.find('[role=log] button').exists()).toBe(false)
})

test('preserves a manual edit made while a Builder draft request is pending', async () => {
  const draft = ref({ filters: [], filter_groups: [], filter_type: 'AND' })
  const { wrapper } = await mount({ draft })
  let respond
  mocks.runAction = vi.fn().mockImplementation(
    () =>
      new Promise((resolve) => {
        respond = resolve
      })
  )
  await send(wrapper, 'Add a condition')
  const manual = { ...draft.value, filter_type: 'OR' }
  draft.value = manual
  respond({
    summary: 'Updated.',
    result: { draft: { ...manual, filters: [{ id: 'old' }] } },
  })
  await flushPromises()
  expect(draft.value).toEqual(manual)
  expect(wrapper.get('textarea').element.value).toBe('Add a condition')
  expect(wrapper.text()).toContain('kumaInlinePrompt.draftChanged')
})
