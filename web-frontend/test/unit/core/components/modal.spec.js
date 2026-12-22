import { h } from 'vue'
import { flushPromises } from '@vue/test-utils'
import AIProviderModelCombobox from '@baserow/modules/core/components/ai/AIProviderModelCombobox'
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

    await pressEscape()
    expect(testApp.body.get('.dropdown__items').classes()).toContain('hidden')
    expect(document.activeElement).toBe(dropdown.element)

    await pressEscape({ repeat: true })
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(true)
    await pressEscape()
    expect(testApp.body.find('.modal__wrapper').exists()).toBe(false)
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
