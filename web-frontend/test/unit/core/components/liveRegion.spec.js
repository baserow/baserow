import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { DOMWrapper, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { TestApp } from '@baserow/test/helpers/testApp'
import Alert from '@baserow/modules/core/components/Alert'
import TrashModal from '@baserow/modules/core/components/trash/TrashModal'
import Toasts from '@baserow/modules/core/components/toasts/Toasts'
import LiveRegion from '@baserow/modules/core/components/LiveRegion'
import { onClickOutside } from '@baserow/modules/core/utils/dom'
import { createAnnouncer } from '@baserow/modules/core/utils/announcement'

describe('Action announcements', () => {
  let region, app, announce
  beforeEach(() => {
    app = new TestApp()
    announce = app.nuxtApp.$announcer.announce
    region = mount(LiveRegion)
  })
  afterEach(async () => {
    vi.useRealTimers()
    region.unmount()
    await app.afterEach()
  })

  test('repeats identical results on later actions, merging duplicates within an update', async () => {
    vi.useFakeTimers()
    const status = region.get('[role=status]')
    expect(status.text()).toBe('')
    announce('Saved')
    announce('Saved')
    await vi.advanceTimersByTimeAsync(60)
    expect(status.text()).toBe('Saved')
    announce('Saved')
    await nextTick()
    expect(status.text()).toBe('')
    await vi.advanceTimersByTimeAsync(60)
    expect(status.text()).toBe('Saved')
    expect(region.get('[role=status]').element).toBe(status.element)
  })

  test('a result cannot leak into a new dialog or another app', async () => {
    vi.useFakeTimers()
    const other = createAnnouncer()
    const messages = { status: '', alert: '' }
    const unregister = other.register(messages, null)
    announce('Page results')
    other.announce('Other app')
    const dialog = mount(LiveRegion)
    await vi.advanceTimersByTimeAsync(60)
    expect(dialog.text()).toBe('')
    expect(region.text()).toBe('')
    expect(messages.status).toBe('Other app')
    dialog.unmount()
    unregister()
  })

  test('suppresses late background results and clears the last pending timer', async () => {
    vi.useFakeTimers()
    const announcer = createAnnouncer()
    const dialog = document.createElement('div')
    const messages = { status: '', alert: '' }
    const unregister = announcer.register(messages, dialog)
    announcer.announce('Old search', { source: document.body })
    announcer.announce('Failure', { source: dialog })
    announcer.announce('Failure', { source: dialog, urgent: true })
    await vi.advanceTimersByTimeAsync(60)
    expect(messages).toEqual({ status: '', alert: 'Failure' })
    announcer.announce('Pending')
    unregister()
    await vi.advanceTimersByTimeAsync(60)
    expect(messages.status).toBe('')
  })

  test('a late save can reach its parent but not a replacement dialog', async () => {
    vi.useFakeTimers()
    const parent = mount(LiveRegion)
    const child = mount(LiveRegion)
    const saved = app.nuxtApp.$announcer.captureAnnouncer()
    child.unmount()
    saved('Changes saved.')
    await vi.advanceTimersByTimeAsync(60)
    expect(parent.text()).toBe('Changes saved.')
    expect(region.text()).toBe('')

    const other = mount(LiveRegion)
    saved('Unrelated save')
    await vi.advanceTimersByTimeAsync(60)
    expect(other.text()).toBe('')
    other.unmount()
    parent.unmount()
  })

  test('a teleported menu can only announce in its own active dialog', async () => {
    vi.useFakeTimers()
    const announcer = createAnnouncer()
    const row = Symbol('row')
    const viewer = Symbol('viewer')
    const parent = { status: '', alert: '' }
    const child = { status: '', alert: '' }
    const menu = { source: document.body, scope: row }
    const closeRow = announcer.register(
      parent,
      document.createElement('div'),
      row
    )
    const closeViewer = announcer.register(
      child,
      document.createElement('div'),
      viewer
    )
    announcer.announce('Covered', menu)
    await vi.advanceTimersByTimeAsync(60)
    expect(child.status).toBe('')
    closeViewer()
    announcer.announce('Visible', menu)
    await vi.advanceTimersByTimeAsync(60)
    expect(parent.status).toBe('Visible')
    closeRow()
  })

  test('only the innermost mounted region announces, even as a dialog closes', async () => {
    vi.useFakeTimers()
    const dialog = mount(LiveRegion)
    announce('Comment added')
    await vi.advanceTimersByTimeAsync(60)
    expect(dialog.get('[role=status]').text()).toBe('Comment added')
    expect(region.text()).toBe('')
    announce('Done')
    dialog.unmount()
    await vi.advanceTimersByTimeAsync(60)
    expect(region.get('[role=status]').text()).toBe('Done')
  })

  test('skips static hints, loading and unrelated renders, excluding actions', async () => {
    vi.useFakeTimers()
    const alert = mount(Alert, {
      global: { mocks: { $announcer: app.nuxtApp.$announcer } },
      props: { type: 'info-neutral' },
      slots: { title: 'Profile', default: 'Saved', actions: 'Dismiss' },
    })
    await vi.advanceTimersByTimeAsync(60)
    expect(region.text()).toBe('')
    await alert.setProps({ type: 'success', loading: true })
    await vi.advanceTimersByTimeAsync(60)
    expect(region.text()).toBe('')
    await alert.setProps({ loading: false })
    await vi.advanceTimersByTimeAsync(60)
    expect(region.get('[role=status]').text()).toBe('Profile Saved')
    await alert.setProps({ width: 400 })
    expect(region.text()).toBe('Profile Saved')
    expect(region.get('[role=alert]').text()).toBe('')
    alert.unmount()
  })

  test('withdraws a transient alert that disappeared before delivery', async () => {
    vi.useFakeTimers()
    const alert = mount(Alert, {
      global: { mocks: { $announcer: app.nuxtApp.$announcer } },
      props: { type: 'error' },
      slots: { default: 'Invalid' },
    })
    alert.unmount()
    await vi.advanceTimersByTimeAsync(60)
    expect(region.text()).toBe('')
  })

  test('ordinary toasts stay polite and errors interrupt without stealing focus', async () => {
    const wrapper = await app.mount(Toasts)
    vi.useFakeTimers()
    const input = document.createElement('input')
    document.body.append(input)
    input.focus()
    await app.store.dispatch('toast/success', {
      title: 'Saved',
      message: 'All changes',
    })
    await vi.advanceTimersByTimeAsync(60)
    expect(region.get('[role=status]').text()).toBe('Saved All changes')
    expect(region.get('[role=alert]').text()).toBe('')
    await app.store.dispatch('toast/error', { title: 'Save failed' })
    await vi.advanceTimersByTimeAsync(60)
    expect(region.get('[role=alert]').text()).toBe('Save failed')
    expect(document.activeElement).toBe(input)
    expect(wrapper.findAll('[role=alert]')).toHaveLength(0)
    input.remove()
  })

  test('closing an error toast reaches the outside-click listener on the page', async () => {
    const wrapper = await app.mount(Toasts)
    const onOutside = vi.fn()
    const remove = onClickOutside(region.element, onOutside)
    try {
      await app.store.dispatch('toast/error', { title: 'Save failed' })
      const close = wrapper.get('.toast__close')
      await close.trigger('mousedown')
      await close.trigger('click')
      expect(onOutside).toHaveBeenCalledOnce()
    } finally {
      remove()
    }
  })

  test('the restore button consumes both Escape events before the modal sees them', async () => {
    const wrapper = await app.mount(Toasts)
    await app.store.dispatch('toast/restore', {
      trash_item_type: 'field',
      trash_item_id: 7,
    })
    const button = wrapper.get('button.toast-button')
    button.element.focus()
    const closeModal = vi.fn()
    window.addEventListener('keydown', closeModal)
    window.addEventListener('keyup', closeModal)
    try {
      await button.trigger('keydown', { key: 'Escape' })
      await button.trigger('keyup', { key: 'Escape' })
      expect(closeModal).not.toHaveBeenCalled()
      expect(wrapper.find('button.toast-button').exists()).toBe(false)
    } finally {
      window.removeEventListener('keydown', closeModal)
      window.removeEventListener('keyup', closeModal)
    }
  })

  test('restoring from the trash announces in the modal and focuses the next entry', async () => {
    const entries = [1, 2].map((id) => ({
      id,
      trash_item_id: 10 + id,
      trash_item_type: 'field',
      user_who_trashed: 'Ada',
      name: `Notes ${id}`,
    }))
    app.mock.onGet('/trash/').reply(200, {
      workspaces: [{ id: 1, name: 'Events', applications: [], trashed: false }],
    })
    app.mock
      .onGet('/trash/workspace/1/')
      .reply(200, { count: 2, results: entries })
    let confirm
    app.mock
      .onPatch('/trash/restore/', {
        trash_item_id: 11,
        trash_item_type: 'field',
      })
      .reply(
        () =>
          new Promise((resolve) => {
            confirm = resolve
          })
      )
    // Use the real Teleport so updates preserve the focused button and region.
    const trash = await app.mount(TrashModal, {
      global: { stubs: { Teleport: false } },
    })
    await trash.vm.show()
    const modal = new DOMWrapper(document.body).get('.modal__box')
    const first = modal.get('[data-restore-entry="1"]')
    const second = modal.get('[data-restore-entry="2"]')
    first.element.focus()
    await first.trigger('click')
    await vi.waitFor(() => expect(confirm).toBeTypeOf('function'))
    const status = modal.get('.live-region [role=status]')
    expect(status.text()).toBe('')
    expect(document.activeElement).toBe(first.element)
    confirm([200, {}])
    await vi.waitFor(() =>
      expect(status.text()).toContain('restoreToast.restored')
    )
    expect(modal.find('[data-restore-entry="1"]').exists()).toBe(false)
    expect(document.activeElement).toBe(second.element)
    expect(region.text()).toBe('')
  })

  test('restore stays reachable until activated, then returns to the adjacent field', async () => {
    const wrapper = await app.mount(Toasts)
    const next = document.createElement('button')
    next.id = 'adjacent'
    document.body.append(next)
    app.mock
      .onPatch('/trash/restore/', {
        trash_item_type: 'field',
        trash_item_id: 7,
      })
      .reply(200)
    vi.useFakeTimers()
    await app.store.dispatch('toast/restore', {
      trash_item_type: 'field',
      trash_item_id: 7,
      returnFocus: { target: '#adjacent', focusOnMount: true },
    })
    await vi.advanceTimersByTimeAsync(6000)
    const button = wrapper.get('button.toast-button')
    expect(document.activeElement).toBe(button.element)
    expect(region.text()).toContain('restoreToast.deleted')
    await button.trigger('click')
    await vi.advanceTimersByTimeAsync(100)
    expect(region.text()).toContain('restoreToast.restored')
    expect(wrapper.find('button.toast-button').exists()).toBe(false)
    expect(document.activeElement).toBe(next)
    next.remove()
  })
})
