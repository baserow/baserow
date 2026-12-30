import GridViewRowAdd from '@baserow/modules/database/components/view/grid/GridViewRowAdd'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('GridViewRowAdd component', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const mountAddRow = (includeRowDetails) =>
    testApp.mount(GridViewRowAdd, {
      props: { visibleFields: [], includeRowDetails, storePrefix: 'page/' },
    })

  test('the line with the row details is a named button that adds a row and lets go of focus', async () => {
    const wrapper = await mountAddRow(true)
    const button = wrapper.get('button.grid-view__add-row')

    expect(button.attributes('type')).toBe('button')
    expect(button.attributes('aria-label')).toBe('gridView.addRow')
    expect(button.attributes('tabindex')).toBeUndefined()
    expect(button.attributes('aria-hidden')).toBeUndefined()

    button.element.focus()
    expect(document.activeElement).toBe(button.element)
    await button.trigger('click')

    expect(wrapper.emitted('add-row')).toHaveLength(1)
    expect(document.activeElement).not.toBe(button.element)
  })

  test('the line of the other section is left out of Tab and the screen reader', async () => {
    const wrapper = await mountAddRow(false)
    const button = wrapper.get('button.grid-view__add-row')

    expect(button.attributes('tabindex')).toBe('-1')
    expect(button.attributes('aria-hidden')).toBe('true')
    expect(button.attributes('aria-label')).toBeUndefined()

    await button.trigger('click')

    expect(wrapper.emitted('add-row')).toHaveLength(1)

    button.element.focus()
    await button.trigger('mousedown', { button: 2 })
    expect(document.activeElement).not.toBe(button.element)
    await button.trigger('contextmenu', { button: 2 })

    expect(wrapper.emitted('add-rows')).toHaveLength(1)

    vi.spyOn(button.element, 'matches').mockImplementation(
      (selector) => selector !== ':focus-visible'
    )
    button.element.focus()

    expect(document.activeElement).not.toBe(button.element)
  })
})
