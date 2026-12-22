import { flushPromises } from '@vue/test-utils'
import { TestApp } from '@baserow/test/helpers/testApp'
import GridViewFieldURL from '@baserow/modules/database/components/view/grid/fields/GridViewFieldURL'
import GridViewFieldEmail from '@baserow/modules/database/components/view/grid/fields/GridViewFieldEmail'
import GridViewFieldPhoneNumber from '@baserow/modules/database/components/view/grid/fields/GridViewFieldPhoneNumber'
import GridViewFieldButton from '@baserow/modules/database/components/view/grid/fields/GridViewFieldButton'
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
    await testApp.afterEach()
  })

  function mountCell(component, type, value) {
    return testApp.mount(component, {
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

  test.each([
    ['url', GridViewFieldURL, 'https://example.org'],
    ['email', GridViewFieldEmail, 'test@example.org'],
    ['phone_number', GridViewFieldPhoneNumber, '12345'],
    [
      'formula',
      GridViewFieldButton,
      { url: 'https://example.org', label: 'Visit' },
    ],
  ])(
    '%s links retain native activation and grid navigation',
    async (type, component, value) => {
      const wrapper = await mountCell(component, type, value)
      const link = wrapper.get('a[href]')
      link.element.focus()
      await link.trigger('keydown', { key: 'Enter' })
      expect(wrapper.find('input').exists()).toBe(false)
      await link.trigger('keydown', { key: 'ArrowDown' })
      await link.trigger('keydown', { key: 'Tab' })
      expect(wrapper.emitted('selectBelow')).toHaveLength(1)
      expect(wrapper.emitted('selectNext')).toHaveLength(1)
      if (type !== 'formula') {
        await link.trigger('keydown', { key: 'Delete' })
        expect(wrapper.emitted('update')).toHaveLength(1)
        const first = type === 'phone_number' ? '5' : 'h'
        const key = new KeyboardEvent('keydown', {
          key: first,
          bubbles: true,
          cancelable: true,
        })
        link.element.dispatchEvent(key)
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
        button.dispatchEvent(
          new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })
        )
        await flushPromises()
        expect(cell.emitted('editing-changed')).toBeUndefined()
        expect(document.activeElement).toBe(button)
        button.blur()
        document.body.dispatchEvent(
          new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })
        )
        await flushPromises()
        expect(cell.emitted('editing-changed')).toEqual([[true]])
      } finally {
        button.remove()
      }
    }
  )

  test('the text editor receives the initial character exactly once', async () => {
    const cell = await mountCell(GridViewFieldText, 'text', 'Old')
    const key = new KeyboardEvent('keydown', {
      key: 'L',
      bubbles: true,
      cancelable: true,
    })
    document.body.dispatchEvent(key)
    await flushPromises()
    expect(cell.get('input').element.value).toBe('L')
    expect(key.defaultPrevented).toBe(true)
  })

  test.each([{ key: 'Dead' }, { key: 'c', ctrlKey: true, metaKey: true }])(
    'does not replace text for a dead key or a shortcut (%o)',
    async (options) => {
      const cell = await mountCell(GridViewFieldText, 'text', 'Old')
      const key = new KeyboardEvent('keydown', { cancelable: true, ...options })
      document.body.dispatchEvent(key)
      await flushPromises()
      expect(key.defaultPrevented).toBe(false)
      expect(cell.find('input').exists()).toBe(false)
    }
  )

  test.each([{ isComposing: true }, { keyCode: 229 }])(
    'leaves composition input to the browser (%o)',
    async (options) => {
      const cell = await mountCell(GridViewFieldText, 'text', 'Old')
      const key = new KeyboardEvent('keydown', {
        key: 'a',
        cancelable: true,
        ...options,
      })
      document.body.dispatchEvent(key)
      await flushPromises()
      expect(key.defaultPrevented).toBe(false)
      expect(cell.get('input').element.value).toBe('')
    }
  )
})
