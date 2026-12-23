import { h, ref } from 'vue'
import { flushPromises } from '@vue/test-utils'
import AIProviderModelCombobox from '@baserow/modules/core/components/ai/AIProviderModelCombobox'
import CodeEditor from '@baserow/modules/core/components/CodeEditor'
import Dropdown from '@baserow/modules/core/components/Dropdown'
import RichTextEditor from '@baserow/modules/core/components/editor/RichTextEditor'
import FormulaInputField from '@baserow/modules/core/components/formula/FormulaInputField'
import Modal from '@baserow/modules/core/components/Modal'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('Modal Escape handling', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  async function openModal(content, props = {}) {
    const wrapper = await testApp.mount(Modal, {
      props,
      slots: { default: content },
      global: { stubs: { Teleport: false } },
    })
    wrapper.vm.show()
    await flushPromises()
    return wrapper
  }

  async function pressEscape(options = {}) {
    for (const type of ['keydown', 'keyup']) {
      document.activeElement.dispatchEvent(
        new KeyboardEvent(type, {
          key: 'Escape',
          // ProseMirror checks the native key code when handling Escape.
          keyCode: 27,
          bubbles: true,
          cancelable: true,
          ...options,
        })
      )
    }
    // Modal removal is deferred to allow outside click handlers to run.
    await new Promise((resolve) => setTimeout(resolve))
  }

  test('returns focus from the dropdown search without reopening the list or closing the modal', async () => {
    await openModal('<Dropdown><DropdownItem name="A" value="a" /></Dropdown>')
    const dropdown = testApp.body.get('.dropdown')
    await dropdown.get('.dropdown__selected').trigger('click')
    await flushPromises()
    expect(document.activeElement).toBe(dropdown.get('input').element)

    await pressEscape({ isComposing: true })
    expect(dropdown.get('.dropdown__items').classes()).not.toContain('hidden')
    await pressEscape()
    expect(testApp.body.get('.dropdown__items').classes()).toContain('hidden')
    expect(document.activeElement).toBe(dropdown.element)

    await pressEscape({ repeat: true })
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(true)
    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
  })

  test('returning to the browser tab does not reopen a dismissed dropdown', async () => {
    await openModal('<Dropdown /><button>Next</button>')
    const dropdown = testApp.body.get('.dropdown')
    dropdown.element.focus()
    await flushPromises()
    expect(document.activeElement).toBe(dropdown.get('input').element)
    await pressEscape()
    expect(document.activeElement).toBe(dropdown.element)

    // The browser keeps the active element while the window loses focus.
    await dropdown.trigger('focusout')
    await dropdown.trigger('focusin')
    expect(dropdown.get('.dropdown__items').classes()).toContain('hidden')
    expect(document.activeElement).toBe(dropdown.element)

    testApp.body.get('button').element.focus()
    dropdown.element.focus()
    await flushPromises()
    expect(document.activeElement).toBe(dropdown.get('input').element)
  })

  test('keeps the dropdown open when a footer control handles Escape', async () => {
    await openModal(`
      <Dropdown :show-search="false" show-footer>
        <template #footer><button @keydown.esc.prevent>Action</button></template>
      </Dropdown>
    `)
    await testApp.body.get('.dropdown__selected').trigger('click')
    testApp.body.get('button').element.focus()

    await pressEscape()
    expect(testApp.body.get('.dropdown__items').classes()).not.toContain(
      'hidden'
    )
  })

  test('closes a nested dropdown before the list containing it', async () => {
    await openModal(`
      <Dropdown :show-search="false" show-footer>
        <template #footer><Dropdown /></template>
      </Dropdown>
    `)
    const [outer, inner] = testApp.body.findAll('.dropdown')
    outer.element.focus()
    await flushPromises()
    inner.element.focus()
    await flushPromises()
    expect(document.activeElement).toBe(inner.get('input').element)

    await pressEscape()
    expect(inner.get('.dropdown__items').classes()).toContain('hidden')
    expect(outer.get('.dropdown__items').classes()).not.toContain('hidden')
    expect(document.activeElement).toBe(inner.element)

    await pressEscape()
    expect(outer.get('.dropdown__items').classes()).toContain('hidden')
    expect(document.activeElement).toBe(outer.element)
  })

  test('a covered dropdown cannot take Escape from a newer modal', async () => {
    await openModal('<Dropdown :show-search="false" />')
    const dropdown = testApp.body.get('.dropdown')
    dropdown.element.focus()
    await flushPromises()
    const dialog = await openModal('<p>Second</p>', { canClose: false })

    await pressEscape()
    expect(dropdown.get('.dropdown__items').classes()).not.toContain('hidden')
    expect(testApp.body.findAll('.modal__wrapper')).toHaveLength(2)

    await dialog.setProps({ canClose: true })
    await pressEscape()
    expect(testApp.body.findAll('.modal__wrapper')).toHaveLength(1)
    expect(dropdown.get('.dropdown__items').classes()).not.toContain('hidden')
    await pressEscape()
    expect(dropdown.get('.dropdown__items').classes()).toContain('hidden')
  })

  test('a non-closable modal stays open after its dropdown closes', async () => {
    await openModal('<Dropdown :show-search="false" />', { canClose: false })
    const dropdown = testApp.body.get('.dropdown')
    dropdown.element.focus()
    await flushPromises()
    expect(dropdown.get('.dropdown__items').classes()).not.toContain('hidden')

    await pressEscape()
    expect(dropdown.get('.dropdown__items').classes()).toContain('hidden')
    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(true)
  })

  test('disabling an open dropdown gives Escape back to the modal', async () => {
    await openModal('<p>Content</p>')
    const dropdown = await testApp.mount(Dropdown)
    dropdown.element.focus()
    await flushPromises()
    expect(dropdown.get('.dropdown__items').classes()).not.toContain('hidden')
    await dropdown.setProps({ disabled: true })

    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
  })

  test('a dropdown unmounted while loading never takes the keyboard', async () => {
    await openModal('<p>Content</p>')
    const loading = Promise.withResolvers()
    const dropdown = await testApp.mount(Dropdown, {
      props: { beforeShow: () => loading.promise, showSearch: false },
    })
    const opening = dropdown.vm.show()
    dropdown.unmount()
    loading.resolve()
    await opening

    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
  })

  test('dismisses teleported suggestions without closing the dialog', async () => {
    await openModal(() => h(AIProviderModelCombobox, { suggestions: ['A'] }))
    const input = testApp.body.get('input')
    input.element.focus()
    await flushPromises()
    const combobox = testApp.body.get('[role="combobox"]')
    expect(combobox.attributes('aria-expanded')).toBe('true')

    await pressEscape()
    expect(combobox.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(input.element)
    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
  })

  test('Escape closes the expanded code editor before its settings dialog', async () => {
    const code = ref('body {')
    const dialog = await openModal(() =>
      h(CodeEditor, {
        language: 'css',
        modelValue: code.value,
        'onUpdate:modelValue': (value) => (code.value = value),
      })
    )
    const editor = dialog.getComponent(CodeEditor)
    await vi.waitFor(() => expect(editor.vm.modalEditor).toBeTruthy())
    await testApp.body.get('.code-editor__expand').trigger('click')
    const expanded = testApp.body.get('.code-editor--modal .tiptap')
    await vi.waitFor(() =>
      expect(document.activeElement).toBe(expanded.element)
    )

    await expanded.trigger('keydown', { key: 'Enter', keyCode: 13 })
    expect(code.value).toBe('body {\n  ')
    editor.vm.modalEditor.commands.insertContent('color: red;\n}')
    await pressEscape({ isComposing: true })
    expect(document.activeElement).toBe(expanded.element)
    await pressEscape()
    expect(testApp.body.find('.code-editor--modal').exists()).toBe(false)
    expect(dialog.emitted('hidden')).toBeUndefined()

    const inline = testApp.body.get('.code-editor .tiptap')
    expect(inline.element.textContent).toBe('body {\n  color: red;\n}')
    inline.element.focus()
    await pressEscape({ repeat: true })
    expect(dialog.emitted('hidden')).toBeUndefined()
    await pressEscape()
    expect(dialog.emitted('hidden')).toHaveLength(1)
  })

  async function openFormulaExplorer(target) {
    const dialog = await openModal(() =>
      h(FormulaInputField, {
        value: '42',
        mode: 'advanced',
        nodesHierarchy: [{ type: 'data', name: 'Data', nodes: [] }],
      })
    )
    const input = testApp.body.get('.formula-input-field .tiptap')
    input.element.focus()
    await flushPromises()
    const explorer = () => testApp.body.find('.formula-input-explorer-context')
    expect(explorer().exists()).toBe(true)
    if (target === 'search') {
      const search = explorer().get('input')
      await search.trigger('mousedown')
      search.element.focus()
      expect(document.activeElement).toBe(search.element)
    }
    return { dialog, input, explorer }
  }

  test.each(['editor', 'search'])(
    'Escape from the formula %s dismisses the explorer before the dialog',
    async (target) => {
      const { dialog, input, explorer } = await openFormulaExplorer(target)
      await pressEscape({ repeat: true })
      expect(explorer().exists()).toBe(true)
      await pressEscape()
      expect(explorer().exists()).toBe(false)
      expect(dialog.emitted('hidden')).toBeUndefined()
      expect(document.activeElement).toBe(input.element)
      expect(input.text()).toContain('42')

      await pressEscape()
      expect(dialog.emitted('hidden')).toHaveLength(1)
    }
  )

  test('a scrolled-away formula explorer with focus in search releases Escape', async () => {
    let onIntersection
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(callback) {
          this.callback = callback
        }

        observe(target) {
          if (target.querySelector('.formula-input-field')) {
            onIntersection = this.callback
          }
        }

        disconnect() {}
      }
    )
    try {
      const { dialog, explorer } = await openFormulaExplorer('search')
      onIntersection([{ isIntersecting: false }])
      await flushPromises()
      expect(explorer().exists()).toBe(false)
      await pressEscape()
      expect(dialog.emitted('hidden')).toHaveLength(1)
    } finally {
      vi.unstubAllGlobals()
    }
  })

  test('a comment mention takes Escape before the dialog around the editor', async () => {
    const dialog = await openModal(() =>
      h(RichTextEditor, {
        modelValue: '',
        enterStopEdit: true,
        mentionableUsers: [{ user_id: 1, name: 'Ada' }],
      })
    )
    const editor = dialog.getComponent(RichTextEditor)
    const input = testApp.body.get('.tiptap')
    input.element.focus()
    editor.vm.editor.commands.insertContent('@')
    await flushPromises()
    expect(testApp.body.find('.rich-text-editor__mention-list').exists()).toBe(
      true
    )

    await pressEscape({ isComposing: true })
    expect(testApp.body.find('.rich-text-editor__mention-list').exists()).toBe(
      true
    )
    await pressEscape()
    expect(testApp.body.find('.rich-text-editor__mention-list').exists()).toBe(
      false
    )
    expect(document.activeElement).toBe(input.element)
    expect(input.text()).toBe('@')

    await pressEscape({ repeat: true })
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(true)
    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
    expect(editor.emitted('stop-edit')).toBeUndefined()
  })

  test('a mention with no matching users leaves Escape to the dialog', async () => {
    const dialog = await openModal(() =>
      h(RichTextEditor, {
        modelValue: '',
        mentionableUsers: [{ user_id: 1, name: 'Ada' }],
      })
    )
    testApp.body.get('.tiptap').element.focus()
    dialog.getComponent(RichTextEditor).vm.editor.commands.insertContent('@xyz')
    await flushPromises()
    expect(testApp.body.find('.rich-text-editor__mention-list').exists()).toBe(
      false
    )
    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
  })

  test('only the last opened sibling modal handles Escape', async () => {
    await openModal('<p>First</p>')
    await openModal('<p>Second</p>')
    await pressEscape()
    expect(testApp.body.findAll('.modal__wrapper')).toHaveLength(1)
    expect(testApp.body.get('.modal__wrapper').text()).toBe('First')
    expect(document.body.classList.contains('prevent-scroll')).toBe(true)
    await pressEscape()
    expect(document.body.classList.contains('prevent-scroll')).toBe(false)
  })

  test('a modal consumes Escape once, even when reopened before removal', async () => {
    const dialog = await openModal('<p>Content</p>')
    const event = new KeyboardEvent('keydown', {
      key: 'Escape',
      cancelable: true,
    })
    window.dispatchEvent(event)
    dialog.vm.hide()
    dialog.vm.show()
    await new Promise((resolve) => setTimeout(resolve))

    expect(dialog.emitted('hidden')).toHaveLength(1)
    expect(event.defaultPrevented).toBe(true)
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(true)
    await pressEscape()
    expect(dialog.emitted('hidden')).toHaveLength(2)
  })

  test('closes a teleported child before its parent', async () => {
    const parent = await openModal('<Modal><input /></Modal>')
    parent.getComponent(Modal).vm.show()
    await flushPromises()
    const modals = testApp.body.findAll('.modal__wrapper')
    expect(modals).toHaveLength(2)
    expect(modals[0].element.contains(modals[1].element)).toBe(false)

    await pressEscape()
    expect(testApp.body.find('input').exists()).toBe(false)
    expect(testApp.body.get('.modal__wrapper').element).toBe(modals[0].element)
    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
  })
})
