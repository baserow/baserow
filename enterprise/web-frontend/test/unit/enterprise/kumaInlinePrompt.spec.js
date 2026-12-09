import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { afterEach, describe, expect, test, vi } from 'vitest'
import { ref } from 'vue'

import KumaInlinePrompt from '@baserow_enterprise/components/assistant/KumaInlinePrompt'

const mocks = vi.hoisted(() => ({
  available: true,
  runAction: vi.fn(),
  dispatch: null,
}))

// Reactive like the store, so a change re-evaluates what depends on it.
const selectedWorkspace = ref({ id: 1 })

vi.mock('@baserow_enterprise/services/assistant', () => ({
  default: () => ({ runAction: mocks.runAction }),
}))

vi.mock('vuex', async (importOriginal) => ({
  ...(await importOriginal()),
  useStore: () => ({
    getters: {
      get 'workspace/getSelected'() {
        return selectedWorkspace.value
      },
    },
    dispatch: mocks.dispatch,
  }),
}))

vi.mock('@baserow_enterprise/utils/assistant', () => ({
  isAssistantAvailable: () => mocks.available,
}))

function mount(props = {}) {
  return mountSuspended(KumaInlinePrompt, {
    props: {
      title: 'Create a field',
      placeholder: 'Describe the field',
      submitLabel: 'Create field',
      workingLabel: 'Writing your field…',
      action: 'create_field',
      parameters: { table_id: 3 },
      ...props,
    },
  })
}

async function openAndType(wrapper, text) {
  await wrapper.find('.kuma-inline-prompt__link').trigger('click')
  await wrapper.find('textarea').setValue(text)
}

function submitButton(wrapper) {
  return wrapper.find('.kuma-inline-prompt__actions button:last-child')
}

describe('KumaInlinePrompt', () => {
  afterEach(() => {
    mocks.runAction.mockReset()
    mocks.available = true
    mocks.dispatch = null
    selectedWorkspace.value = { id: 1 }
  })

  test('renders the link when Kuma is available', async () => {
    const wrapper = await mount({ linkLabel: 'Ask Kuma', withDivider: true })

    expect(wrapper.find('.kuma-inline-prompt__link').text()).toBe('Ask Kuma')
    expect(wrapper.find('.kuma-inline-prompt__divider').exists()).toBe(true)
    expect(wrapper.find('textarea').exists()).toBe(false)
  })

  test('renders nothing when Kuma is not available', async () => {
    mocks.available = false
    const wrapper = await mount()

    expect(wrapper.find('.kuma-inline-prompt').exists()).toBe(false)
  })

  test('renders nothing when the host disables it', async () => {
    const wrapper = await mount({ enabled: false })

    expect(wrapper.find('.kuma-inline-prompt').exists()).toBe(false)
  })

  test('fills the request with a suggestion', async () => {
    const wrapper = await mount({
      suggestions: [{ key: 'a', label: 'Use a date', prompt: 'A date field' }],
    })
    await wrapper.find('.kuma-inline-prompt__link').trigger('click')

    const suggestions = wrapper.findAll('.kuma-inline-prompt__suggestion')
    expect(suggestions.map((s) => s.text())).toEqual(['Use a date'])
    await suggestions[0].trigger('click')
    expect(wrapper.find('textarea').element.value).toBe('A date field')
  })

  test('sends the request and shows the summary', async () => {
    mocks.runAction.mockResolvedValue({
      changed: true,
      summary: 'Added a Due date field.',
    })
    const wrapper = await mount()
    await openAndType(wrapper, '  a due date  ')

    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(mocks.runAction).toHaveBeenCalledWith('create_field', 'a due date', {
      table_id: 3,
    })
    // Active while the request was written and sent.
    expect(wrapper.emitted('active')).toEqual([[true], [false]])
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('.kuma-inline-prompt__done').text()).toContain(
      'Added a Due date field.'
    )
  })

  test('undoes the change', async () => {
    mocks.dispatch = vi.fn()
    mocks.runAction.mockResolvedValue({
      changed: true,
      summary: 'Added a field.',
    })
    const wrapper = await mount()
    await openAndType(wrapper, 'a due date')
    await submitButton(wrapper).trigger('click')
    await flushPromises()

    await wrapper
      .find('.kuma-inline-prompt__done-actions button')
      .trigger('click')

    expect(mocks.dispatch).toHaveBeenCalledWith('undoRedo/undo', {
      showLoadingToast: true,
    })
    expect(wrapper.find('.kuma-inline-prompt__done').exists()).toBe(false)
  })

  test('offers no undo when nothing changed', async () => {
    mocks.runAction.mockResolvedValue({
      changed: false,
      summary: 'Nothing to do.',
    })
    const wrapper = await mount()
    await openAndType(wrapper, 'a due date')
    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(wrapper.find('.kuma-inline-prompt__done').text()).not.toContain(
      'kumaInlinePrompt.undo'
    )
  })

  test('the host can dismiss the summary', async () => {
    mocks.runAction.mockResolvedValue({
      changed: true,
      summary: 'Added a field.',
    })
    const wrapper = await mount()
    await openAndType(wrapper, 'a due date')
    await submitButton(wrapper).trigger('click')
    await flushPromises()

    wrapper.vm.dismiss()
    await flushPromises()

    expect(wrapper.find('.kuma-inline-prompt__done').exists()).toBe(false)
  })

  test('does nothing while the request is empty', async () => {
    const wrapper = await mount()
    await openAndType(wrapper, '   ')

    await submitButton(wrapper).trigger('click')

    expect(mocks.runAction).not.toHaveBeenCalled()
  })

  test('shows why the request is blocked and refuses to send it', async () => {
    const wrapper = await mount({ blockedMessage: 'Save first.' })
    await openAndType(wrapper, 'a due date')

    expect(wrapper.find('.kuma-inline-prompt__notice--warning').text()).toBe(
      'Save first.'
    )
    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    await wrapper.find('textarea').trigger('keydown', { key: 'Enter' })
    expect(mocks.runAction).not.toHaveBeenCalled()
  })

  test('is no longer active when closed', async () => {
    const wrapper = await mount()
    await wrapper.find('.kuma-inline-prompt__link').trigger('click')
    await wrapper.find('.kuma-inline-prompt__header button').trigger('click')

    expect(wrapper.emitted('active')).toEqual([[true], [false]])
  })

  test('shows the error and keeps the request', async () => {
    const handled = vi.fn()
    const error = new Error('failed')
    error.handler = {
      getMessage: () => ({ message: 'Kuma could not do it.' }),
      handled,
    }
    mocks.runAction.mockRejectedValue(error)
    const wrapper = await mount()
    await openAndType(wrapper, 'a due date')

    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(wrapper.find('.kuma-inline-prompt__notice--error').text()).toBe(
      'Kuma could not do it.'
    )
    expect(wrapper.find('textarea').element.value).toBe('a due date')
    expect(submitButton(wrapper).text()).toBe('kumaInlinePrompt.tryAgain')
    expect(handled).toHaveBeenCalled()
  })

  test('closes when Kuma stops being available', async () => {
    const wrapper = await mount()
    await wrapper.find('.kuma-inline-prompt__link').trigger('click')

    // Kuma's model is switched off: the workspace in the store changes.
    mocks.available = false
    selectedWorkspace.value = { id: 1 }
    await flushPromises()

    expect(wrapper.find('.kuma-inline-prompt').exists()).toBe(false)
    expect(wrapper.emitted('active').at(-1)).toEqual([false])
  })
})

test('runs the action with its parameters', async () => {
  const result = { changed: true, summary: 'Updated.', result: { value: 42 } }
  mocks.runAction.mockResolvedValueOnce(result)
  const wrapper = await mount({
    action: 'update_service_filters',
    parameters: { kind: 'builder_data_source', id: 12 },
  })
  await openAndType(wrapper, 'Only done tasks')
  await submitButton(wrapper).trigger('click')
  await flushPromises()
  expect(mocks.runAction).toHaveBeenCalledWith(
    'update_service_filters',
    'Only done tasks',
    { kind: 'builder_data_source', id: 12 }
  )
  expect(wrapper.find('.kuma-inline-prompt__done').text()).toContain('Updated.')
})

describe('KumaInlinePrompt applied in the page', () => {
  afterEach(() => {
    mocks.runAction.mockReset()
    mocks.dispatch = null
  })

  test('only sends the request once the host is ready', async () => {
    const wrapper = await mount({ ready: false })
    await openAndType(wrapper, 'every order')

    expect(submitButton(wrapper).attributes('disabled')).toBeDefined()
    await wrapper.setProps({ ready: true })
    expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  test('shows the host content around the request', async () => {
    const wrapper = await mountSuspended(KumaInlinePrompt, {
      props: {
        title: 'Write SQL',
        placeholder: 'Describe the rows',
        submitLabel: 'Write SQL',
        workingLabel: 'Writing…',
        action: 'generate_postgresql_query',
        promptLabel: 'Request',
      },
      slots: {
        'before-prompt': `<template #before-prompt="{ fill }">
          <button class="before" @click="fill('Newest orders')">Newest</button>
        </template>`,
        'after-prompt': `<template #after-prompt="{ prompt }">
          <div class="after">{{ prompt }}</div>
        </template>`,
      },
    })
    await openAndType(wrapper, 'every order')

    expect(wrapper.find('.after').text()).toBe('every order')
    expect(wrapper.find('.kuma-inline-prompt__label').text()).toBe('Request')
    expect(
      wrapper
        .find('.kuma-inline-prompt__textarea')
        .classes('kuma-inline-prompt__textarea--framed')
    ).toBe(true)

    await wrapper.find('.before').trigger('click')

    expect(wrapper.find('textarea').element.value).toBe('Newest orders')
    expect(wrapper.find('.after').text()).toBe('Newest orders')
  })

  test('applies the result, and undoes it through the host', async () => {
    mocks.dispatch = vi.fn()
    const result = { query: 'SELECT 1' }
    mocks.runAction.mockResolvedValue({
      changed: false,
      summary: 'Wrote the query.',
      result,
    })
    const apply = vi.fn(() => ({ changed: true, details: 'Checked.' }))
    const undo = vi.fn()
    const wrapper = await mount({ applyResult: apply, undoResult: undo })
    await openAndType(wrapper, 'every order')
    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(apply).toHaveBeenCalledWith(result)
    expect(wrapper.emitted('done')).toEqual([
      [{ changed: false, summary: 'Wrote the query.', result }],
    ])
    const done = wrapper.find('.kuma-inline-prompt__done')
    expect(done.text()).toContain('Wrote the query.')
    expect(done.find('.kuma-inline-prompt__done-details').text()).toBe(
      'Checked.'
    )

    await wrapper
      .find('.kuma-inline-prompt__done-actions button')
      .trigger('click')

    expect(undo).toHaveBeenCalled()
    expect(mocks.dispatch).not.toHaveBeenCalled()
  })
})
