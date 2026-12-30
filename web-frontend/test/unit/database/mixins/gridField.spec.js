import { afterEach, describe, expect, test, vi } from 'vitest'
import { h, nextTick } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import Papa from 'papaparse'
import gridField from '@baserow/modules/database/mixins/gridField'
import gridFieldInput from '@baserow/modules/database/mixins/gridFieldInput'
import { LOCAL_STORAGE_CLIPBOARD_KEY } from '@baserow/modules/database/utils/clipboard'

const Cell = {
  mixins: [gridField, gridFieldInput],
  emits: ['created'],
  created() {
    this.$emit('created')
  },
  render() {
    return h('div', { ref: 'cell' })
  },
}

describe('gridField', () => {
  test('a selected cell unmounted in the render it was mounted in does not throw', async () => {
    // The parent hides the cell again while it is being created, so Vue unmounts
    // it in the same flush, before its `cell` ref is set and `mounted` runs.
    const Parent = {
      data: () => ({ show: false }),
      render() {
        return this.show
          ? h(Cell, {
              workspaceId: 1,
              field: { id: 1, type: 'text' },
              value: '',
              selected: true,
              readOnly: false,
              storePrefix: '',
              onCreated: () => (this.show = false),
            })
          : h('div')
      },
    }
    const errorHandler = vi.fn()
    const wrapper = mount(Parent, { global: { config: { errorHandler } } })

    wrapper.vm.show = true
    await nextTick()

    expect(wrapper.findComponent(Cell).exists()).toBe(false)
    expect(errorHandler).not.toHaveBeenCalled()
  })
})

describe('Keyboard focus outside a selected cell', () => {
  test.each(['button', 'a'])('a focused <%s> keeps its native keys', (tag) => {
    const wrapper = mount(Cell, {
      props: {
        workspaceId: 1,
        field: { id: 1, type: 'text' },
        value: 'Alice',
        selected: true,
        readOnly: false,
        storePrefix: '',
      },
    })
    const action = document.createElement(tag)
    if (tag === 'a') action.href = '/report'
    document.body.appendChild(action)
    const edit = vi.spyOn(wrapper.vm, 'edit').mockImplementation(() => {})
    const press = (target, key) =>
      target.dispatchEvent(
        new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true })
      )

    try {
      action.focus()
      for (const key of ['Tab', ' ', 'Enter', 'Delete', 'a']) {
        expect(press(action, key)).toBe(true)
      }
      expect(edit).not.toHaveBeenCalled()
      expect(wrapper.emitted('edit-modal')).toBeUndefined()
      expect(wrapper.emitted('selectNext')).toBeUndefined()
      expect(wrapper.emitted('update')).toBeUndefined()

      action.blur()
      press(document.body, 'Tab')
      press(document.body, ' ')
      press(document.body, 'Enter')
      expect(wrapper.emitted('selectNext')).toHaveLength(1)
      expect(wrapper.emitted('edit-modal')).toHaveLength(1)
      expect(edit).toHaveBeenCalledOnce()
    } finally {
      wrapper.unmount()
      action.remove()
    }
  })
})

describe('copying when the page may not use the clipboard API', () => {
  let copied, wrapper
  const field = { id: 1, type: 'text', name: 'Name' }
  const blocked = new DOMException('blocked', 'NotAllowedError')
  const clipboardApi = {
    refused: () => {
      vi.spyOn(navigator.clipboard, 'write').mockRejectedValue(blocked)
      vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValue(blocked)
    },
    missing: () => {
      vi.stubGlobal('ClipboardItem', undefined)
      vi.spyOn(navigator, 'clipboard', 'get').mockReturnValue(undefined)
    },
  }

  const mountSelectedCell = (
    api,
    copyCommandRuns = true,
    selection = Promise.resolve([
      [field],
      [{ field_1: 'Fern' }, { field_1: 'Basil' }],
    ])
  ) => {
    copied = {}
    clipboardApi[api]()
    document.execCommand = vi.fn(() => {
      const event = new Event('copy', { bubbles: true })
      event.clipboardData = { setData: (type, data) => (copied[type] = data) }
      document.body.dispatchEvent(event)
      return copyCommandRuns
    })
    const textType = {
      prepareValueForCopy: (field, value) => value,
      prepareRichValueForCopy: (field, value) => value,
    }
    wrapper = mount(Cell, {
      props: {
        workspaceId: 1,
        field,
        value: 'Fern',
        selected: true,
        readOnly: true,
        storePrefix: '',
      },
      global: {
        mocks: {
          $registry: { get: () => textType },
          $papa: Papa,
          $store: { dispatch: vi.fn(), getters: {} },
          $t: (key) => key,
        },
      },
    })
    wrapper.vm.copySelectionToClipboard(selection)
  }

  const copyFailedToast = ['toast/error', expect.anything(), expect.anything()]

  afterEach(() => {
    wrapper.unmount()
    delete document.execCommand
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  test.each(['refused', 'missing'])(
    'with the clipboard API %s, copied cells and a copied cell land on the clipboard through the copy command',
    async (api) => {
      mountSelectedCell(api)
      await flushPromises()

      expect(copied['text/plain']).toBe('Fern\r\nBasil')
      expect(copied['text/html']).toContain('<td>Basil</td>')

      copied = {}
      window.dispatchEvent(new Event('copy'))
      await flushPromises()

      expect(copied).toStrictEqual({ 'text/plain': 'Fern' })
    }
  )

  test('a refused copy command shows the copy failed message', async () => {
    mountSelectedCell('refused', false)
    await flushPromises()

    expect(wrapper.vm.$store.dispatch).toHaveBeenCalledWith(...copyFailedToast)
  })

  test('cells that fail to load show the copy failed message', async () => {
    mountSelectedCell('refused', true, Promise.reject(new Error('offline')))
    await flushPromises()

    expect(copied).toStrictEqual({})
    expect(wrapper.vm.$store.dispatch).toHaveBeenCalledWith(...copyFailedToast)
  })

  test('cells copied after slower cells stay on the clipboard', async () => {
    let loadSlowCells
    mountSelectedCell(
      'refused',
      true,
      new Promise((resolve) => (loadSlowCells = resolve))
    )
    wrapper.vm.copySelectionToClipboard(
      Promise.resolve([[field], [{ field_1: 'Basil' }]])
    )
    await flushPromises()
    loadSlowCells([[field], [{ field_1: 'Fern' }]])
    await flushPromises()

    expect(copied['text/plain']).toBe('Basil')
    expect(localStorage.getItem(LOCAL_STORAGE_CLIPBOARD_KEY)).toContain('Basil')
    expect(wrapper.vm.$store.dispatch).not.toHaveBeenCalledWith(
      ...copyFailedToast
    )
  })

  test('cells are copied when the page may not use local storage', async () => {
    vi.spyOn(localStorage, 'setItem').mockImplementation(() => {
      throw new DOMException('denied', 'SecurityError')
    })
    mountSelectedCell('refused')
    await flushPromises()

    expect(copied['text/plain']).toBe('Fern\r\nBasil')
  })
})
