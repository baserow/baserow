import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import GridViewFieldURL from '@baserow/modules/database/components/view/grid/fields/GridViewFieldURL'
import GridViewFieldEmail from '@baserow/modules/database/components/view/grid/fields/GridViewFieldEmail'
import GridViewFieldPhoneNumber from '@baserow/modules/database/components/view/grid/fields/GridViewFieldPhoneNumber'
import GridViewFieldButton from '@baserow/modules/database/components/view/grid/fields/GridViewFieldButton'
import GridViewFieldLinkURL from '@baserow/modules/database/components/view/grid/fields/GridViewFieldLinkURL'
import GridViewFieldSingleSelect from '@baserow/modules/database/components/view/grid/fields/GridViewFieldSingleSelect'
import GridViewFieldMultipleSelect from '@baserow/modules/database/components/view/grid/fields/GridViewFieldMultipleSelect'
import GridViewFieldMultipleCollaborators from '@baserow/modules/database/components/view/grid/fields/GridViewFieldMultipleCollaborators'
import GridViewFieldText from '@baserow/modules/database/components/view/grid/fields/GridViewFieldText'

describe('Keyboard shortcuts in a selected grid cell', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  function mountCell(component, type, value, canCreateGridRow = true) {
    return testApp.mount(component, {
      global: { provide: { canCreateGridRow } },
      props: {
        workspaceId: 1,
        storePrefix: 'page/',
        selected: true,
        readOnly: type === 'formula',
        field: { id: 1, name: 'Test', type, select_options: [] },
        value,
      },
    })
  }

  function press(target, key, options = {}) {
    const event = new KeyboardEvent('keydown', {
      key,
      bubbles: true,
      cancelable: true,
      ...options,
    })
    target.dispatchEvent(event)
    return event
  }

  const links = [
    ['url', GridViewFieldURL, 'https://example.org'],
    ['email', GridViewFieldEmail, 'test@example.org'],
    ['phone_number', GridViewFieldPhoneNumber, '12345'],
    [
      'formula',
      GridViewFieldButton,
      { url: 'https://example.org', label: 'Visit' },
    ],
    [
      'formula',
      GridViewFieldLinkURL,
      { url: 'https://example.org', label: 'Visit' },
    ],
  ]

  test.each(links)(
    '%s links open the row with Space and insert once with Shift+Enter [%#]',
    async (type, component, value) => {
      const wrapper = await mountCell(component, type, value)
      const link = wrapper.get('a[href]').element
      link.focus()
      expect(press(link, ' ').defaultPrevented).toBe(true)
      expect(wrapper.emitted('edit-modal')).toHaveLength(1)
      expect(press(link, 'Enter', { shiftKey: true }).defaultPrevented).toBe(
        true
      )
      expect(wrapper.emitted('add-row-after')).toHaveLength(1)
      expect(wrapper.emitted('selectBelow')).toHaveLength(1)
    }
  )

  test('Shift+Enter cannot insert a row without creation permission', async () => {
    const wrapper = await mountCell(
      GridViewFieldURL,
      'url',
      'https://example.org',
      false
    )
    press(wrapper.get('a[href]').element, 'Enter', { shiftKey: true })
    expect(wrapper.emitted('add-row-after')).toBeUndefined()
    expect(wrapper.emitted('selectBelow')).toBeUndefined()
    expect(wrapper.find('input').exists()).toBe(false)
  })

  test.each(links)(
    '%s links retain native activation and grid navigation [%#]',
    async (type, component, value) => {
      const wrapper = await mountCell(component, type, value)
      const link = wrapper.get('a[href]')
      link.element.focus()
      expect(press(link.element, 'Enter').defaultPrevented).toBe(false)
      expect(wrapper.emitted('add-row-after')).toBeUndefined()
      await flushPromises()
      expect(wrapper.find('input').exists()).toBe(false)
      await link.trigger('keydown', { key: 'ArrowDown' })
      await link.trigger('keydown', { key: 'Tab' })
      expect(wrapper.emitted('selectBelow')).toHaveLength(1)
      expect(wrapper.emitted('selectNext')).toHaveLength(1)
      if (type !== 'formula') {
        await link.trigger('keydown', { key: 'Delete' })
        expect(wrapper.emitted('update')).toHaveLength(1)
        const first = type === 'phone_number' ? '5' : 'h'
        const key = press(link.element, first)
        await flushPromises()
        const input = wrapper.get('input').element
        expect(input).toBe(document.activeElement)
        expect(input.value).toBe(first)
        expect(key.defaultPrevented).toBe(true)
      }
    }
  )

  test.each([
    ['single_select', GridViewFieldSingleSelect, null],
    ['multiple_select', GridViewFieldMultipleSelect, []],
    ['multiple_collaborators', GridViewFieldMultipleCollaborators, []],
  ])(
    '%s only opens on Enter sent to the grid',
    async (type, component, value) => {
      const cell = await mountCell(component, type, value)
      const button = document.createElement('button')
      document.body.appendChild(button)
      try {
        button.focus()
        press(button, 'Enter')
        await flushPromises()
        expect(cell.emitted('editing-changed')).toBeUndefined()
        expect(document.activeElement).toBe(button)
        button.blur()
        press(document.body, 'Enter')
        await flushPromises()
        expect(cell.emitted('editing-changed')).toEqual([[true]])
      } finally {
        button.remove()
      }
    }
  )

  test('the text editor receives the initial character exactly once', async () => {
    const cell = await mountCell(GridViewFieldText, 'text', 'Old')
    const key = press(document.body, 'L')
    await flushPromises()
    expect(cell.get('input').element.value).toBe('L')
    expect(key.defaultPrevented).toBe(true)
  })

  test.each(['Win32', 'Linux x86_64'])(
    'Alt shortcuts leave the selected text and browser defaults intact on %s',
    async (platform) => {
      vi.spyOn(navigator, 'platform', 'get').mockReturnValue(platform)
      const cell = await mountCell(GridViewFieldText, 'text', 'Old')
      const event = new KeyboardEvent('keydown', {
        key: 'a',
        altKey: true,
        cancelable: true,
      })
      // Happy DOM reports AltGraph for plain Alt as well.
      vi.spyOn(event, 'getModifierState').mockImplementation(
        (name) => name === 'Alt'
      )
      document.body.dispatchEvent(event)
      await flushPromises()
      expect(event.defaultPrevented).toBe(false)
      expect(cell.find('input').exists()).toBe(false)
      expect(cell.text()).toBe('Old')
    }
  )

  test.each([{ key: 'Dead' }, { key: 'c', ctrlKey: true, metaKey: true }])(
    'does not replace text for a dead key or a shortcut (%o)',
    async ({ key: name, ...options }) => {
      const cell = await mountCell(GridViewFieldText, 'text', 'Old')
      const key = press(document.body, name, options)
      await flushPromises()
      expect(key.defaultPrevented).toBe(false)
      expect(cell.find('input').exists()).toBe(false)
    }
  )

  test.each([{ isComposing: true }, { keyCode: 229 }])(
    'leaves composition input to the browser (%o)',
    async (options) => {
      const cell = await mountCell(GridViewFieldText, 'text', 'Old')
      const key = press(document.body, 'a', options)
      await flushPromises()
      expect(key.defaultPrevented).toBe(false)
      expect(cell.get('input').element.value).toBe('')
    }
  )
})
