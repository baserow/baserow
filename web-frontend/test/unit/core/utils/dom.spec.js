import { onClickOutside, trapFocus } from '@baserow/modules/core/utils/dom'

describe('onClickOutside', () => {
  test('detects an outside click when mousedown propagation is stopped', () => {
    const context = document.createElement('div')
    const outside = document.createElement('div')
    const callback = vi.fn()

    outside.addEventListener('mousedown', (event) => event.stopPropagation())
    document.body.append(context, outside)

    const cancel = onClickOutside(context, callback)

    context.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    context.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    outside.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    outside.dispatchEvent(new MouseEvent('click', { bubbles: true }))

    expect(callback).toHaveBeenCalledOnce()

    cancel()
    context.remove()
    outside.remove()
  })
})

describe('trapFocus', () => {
  let dialog
  let behind

  beforeEach(() => {
    // jsdom lays nothing out, so every field would count as hidden.
    vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}])
    behind = document.createElement('input')
    dialog = document.createElement('div')
    dialog.innerHTML = `
      <input id="first" />
      <input id="hidden" type="hidden" />
      <button id="disabled" disabled>Off</button>
      <button id="last">Save</button>
    `
    document.body.append(behind, dialog)
    behind.focus()
  })

  afterEach(() => {
    vi.restoreAllMocks()
    behind.remove()
    dialog.remove()
  })

  const tab = (shiftKey = false) => {
    const event = new KeyboardEvent('keydown', {
      key: 'Tab',
      shiftKey,
      bubbles: true,
      cancelable: true,
    })
    document.activeElement.dispatchEvent(event)
    return event
  }

  test('moves the focus onto the first field of the dialog', () => {
    trapFocus(dialog)

    expect(document.activeElement.id).toBe('first')
  })

  test('can take the focus itself, leaving the first field alone', () => {
    trapFocus(dialog, { focusFirst: false })

    expect(document.activeElement).toBe(dialog)
    expect(tab().defaultPrevented).toBe(true)
    expect(document.activeElement.id).toBe('first')
  })

  test('Tab and Shift+Tab go round within the dialog', () => {
    trapFocus(dialog)

    expect(tab(true).defaultPrevented).toBe(true)
    expect(document.activeElement.id).toBe('last')
    expect(tab().defaultPrevented).toBe(true)
    expect(document.activeElement.id).toBe('first')
  })

  test('Tab between the fields is left to the browser', () => {
    trapFocus(dialog)

    expect(tab().defaultPrevented).toBe(false)
  })

  test('a dialog with no field takes the focus itself', () => {
    dialog.innerHTML = '<p>Nothing to fill in</p>'

    trapFocus(dialog)

    expect(document.activeElement).toBe(dialog)
    expect(tab().defaultPrevented).toBe(true)
    expect(document.activeElement).toBe(dialog)
  })
})
