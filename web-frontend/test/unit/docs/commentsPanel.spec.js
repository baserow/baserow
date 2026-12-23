import { afterEach, beforeEach, describe, expect, test } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { computed, ref } from 'vue'

import { TestApp } from '@baserow/test/helpers/testApp'
import DocsCommentsPanel from '@baserow/modules/docs/components/DocsCommentsPanel'

describe('DocsCommentsPanel keyboard focus', () => {
  let testApp = null
  let comments = null
  let wrapper = null
  let editable = true

  const message = (text) => ({
    type: 'doc',
    content: [{ type: 'paragraph', content: [{ type: 'text', text }] }],
  })

  // Two threads with one comment each, changed like the API would.
  function createComments() {
    const user = {
      id: testApp.store.getters['auth/getUserId'],
      first_name: 'A',
    }
    const all = ref(
      [1, 2].map((id) => ({
        id,
        resolved: false,
        quote: '',
        comments: [
          {
            id: id * 10,
            user,
            message: message('Hi'),
            created_on: '2026-01-01T00:00:00Z',
          },
        ],
      }))
    )
    const draft = ref(null)
    return {
      threads: computed(() => all.value.filter((t) => t.comments.length)),
      loaded: ref(true),
      loadFailed: ref(false),
      activeId: ref(null),
      draft,
      unsentReplies: new Map(),
      sortByPosition: (threads) => threads,
      isOnPage: () => true,
      cancelDraft: () => (draft.value = null),
      focusPage: () => {
        if (editable) document.querySelector('#page').focus()
        return editable
      },
      createThread: async () => {
        draft.value = null
        return all.value[0]
      },
      setResolved: async (thread, resolved) => {
        all.value = all.value.map((t) =>
          t.id === thread.id ? { ...t, resolved } : t
        )
      },
      deleteComment: async (comment) => {
        all.value = all.value.map((t) => ({
          ...t,
          comments: t.comments.filter((c) => c.id !== comment.id),
        }))
      },
    }
  }

  async function press(label) {
    const button = wrapper.find(`[aria-label="docsComments.${label}"]`)
    button.element.focus()
    await button.trigger('click')
    await flushPromises()
  }

  const focusedThread = () => document.activeElement.dataset.commentThread

  beforeEach(async () => {
    editable = true
    testApp = new TestApp()
    document.body.innerHTML = '<button id="page"></button><div id="app"></div>'
    comments = createComments()
    wrapper = await testApp.mount(DocsCommentsPanel, {
      props: { comments, workspaceId: 1, canComment: true },
      attachTo: '#app',
    })
    await flushPromises()
  })

  afterEach(async () => {
    await testApp.afterEach()
    document.body.innerHTML = ''
  })

  test('moves to the next thread, then to the tab when none is left', async () => {
    await press('resolve')
    expect(focusedThread()).toBe('2')

    await press('delete')
    expect(document.activeElement.getAttribute('role')).toBe('tab')
  })

  test('returns to the edit button when an edit is cancelled', async () => {
    await press('edit')
    await wrapper
      .find('.docs-comment-item--editing .docs-comment-composer')
      .trigger('keydown', { key: 'Escape' })
    await flushPromises()

    expect(document.activeElement.getAttribute('aria-label')).toBe(
      'docsComments.edit'
    )
  })

  test('goes to a new thread once sent, and to the page when cancelled', async () => {
    const composer = () =>
      wrapper.findAllComponents({ name: 'DocsCommentComposer' })[0]
    comments.draft.value = { quote: 'Text' }
    await flushPromises()
    composer().find('.ProseMirror').element.focus()
    await composer().props('send')({})
    await flushPromises()
    expect(focusedThread()).toBe('1')

    const cancel = async () => {
      comments.draft.value = { quote: 'Text' }
      await flushPromises()
      composer().find('.ProseMirror').element.focus()
      await composer().trigger('keydown', { key: 'Escape' })
      await flushPromises()
    }
    await cancel()
    expect(document.activeElement.id).toBe('page')

    // On a narrow window the panel hides the page.
    wrapper.element.style.position = 'absolute'
    await cancel()
    expect(document.activeElement.getAttribute('role')).toBe('tab')
    wrapper.element.style.position = ''

    // A read-only page can't take the focus.
    editable = false
    await cancel()
    expect(document.activeElement.getAttribute('role')).toBe('tab')
  })

  test('goes to the text box when sending with the button fails', async () => {
    const composer = wrapper.findComponent({ name: 'DocsCommentComposer' })
    comments.createThread = async () => {
      // Browsers drop the focus of a disabled button.
      document.activeElement.blur()
      return null
    }
    composer
      .findComponent({ name: 'RichTextEditor' })
      .vm.$emit('update:modelValue', message('Lunch?'))
    await flushPromises()
    const button = composer
      .findAll('.docs-comment-composer__actions button')
      .at(-1)
    button.element.focus()
    await button.trigger('click')
    await flushPromises()

    expect(composer.element.contains(document.activeElement)).toBe(true)
    expect(document.activeElement.className).toContain('ProseMirror')
  })

  test('keeps an unsent reply when the thread is resolved and reopened', async () => {
    const [thread] = comments.threads.value
    const reply = () =>
      wrapper
        .find('[data-comment-thread="1"]')
        .findComponent({ name: 'DocsCommentComposer' })
    comments.activeId.value = thread.id
    await flushPromises()
    reply()
      .findComponent({ name: 'RichTextEditor' })
      .vm.$emit('update:modelValue', message('Not sent yet'))
    await flushPromises()

    await comments.setResolved(thread, true)
    await flushPromises()
    expect(wrapper.find('[data-comment-thread="1"]').exists()).toBe(false)

    await comments.setResolved(thread, false)
    await flushPromises()
    expect(reply().find('.ProseMirror').text()).toBe('Not sent yet')
  })
})
