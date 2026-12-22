import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { TestApp } from '@baserow/test/helpers/testApp'
import Alert from '@baserow/modules/core/components/Alert'
import Toasts from '@baserow/modules/core/components/toasts/Toasts'
import LiveRegion from '@baserow/modules/core/components/LiveRegion'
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
      returnFocus: '#adjacent',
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
