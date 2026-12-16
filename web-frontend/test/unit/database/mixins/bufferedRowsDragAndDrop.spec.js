import { describe, expect, test, vi } from 'vitest'
import { h, reactive } from 'vue'
import { mount } from '@vue/test-utils'
import bufferedRowsDragAndDrop from '@baserow/modules/database/mixins/bufferedRowsDragAndDrop'

const Cards = {
  mixins: [bufferedRowsDragAndDrop],
  data: () => ({ view: { sortings: [] }, clicked: [] }),
  methods: {
    getDragAndDropStoreName: () => 'page/view/gallery',
    rowClick(row) {
      this.clicked.push(row)
    },
  },
  render: () => h('div', [h('div', { class: 'card' })]),
}

describe('bufferedRowsDragAndDrop', () => {
  const fern = { id: 1 }
  const moss = { id: 2 }

  const mountCards = (draggingRow = null) => {
    const getters = reactive({
      'page/view/gallery/getDraggingRow': draggingRow,
    })
    const dispatch = vi.fn((action, payload) => {
      if (action === 'page/view/gallery/startRowDrag') {
        getters['page/view/gallery/getDraggingRow'] = payload.row
      }
      if (action === 'page/view/gallery/cancelRowDrag') {
        getters['page/view/gallery/getDraggingRow'] = null
      }
    })
    const wrapper = mount(Cards, {
      attachTo: document.body,
      global: { mocks: { $store: { getters, dispatch } } },
    })
    const press = {
      button: 0,
      target: wrapper.find('.card').element,
      clientX: 10,
      clientY: 10,
      preventDefault() {},
    }
    return { wrapper, dispatch, press }
  }

  test.each([true, false])(
    'a press whose release never arrived leaves no handler behind (read only: %s)',
    (readOnly) => {
      const { wrapper, press } = mountCards()

      wrapper.vm.rowDown(press, fern, readOnly)
      wrapper.vm.rowDown(press, moss, readOnly)
      window.dispatchEvent(new MouseEvent('mouseup'))

      expect(wrapper.vm.clicked).toEqual([moss])
      wrapper.unmount()
    }
  )

  test('a press after a drag whose release never arrived cancels that drag', () => {
    const { wrapper, dispatch, press } = mountCards(fern)

    wrapper.vm.rowDown(press, moss)
    window.dispatchEvent(new MouseEvent('mouseup'))

    expect(dispatch).toHaveBeenCalledWith(
      'page/view/gallery/cancelRowDrag',
      expect.objectContaining({ row: fern })
    )
    expect(dispatch).not.toHaveBeenCalledWith(
      'page/view/gallery/stopRowDrag',
      expect.anything()
    )
    expect(wrapper.vm.clicked).toEqual([moss])
    wrapper.unmount()
  })

  test('moving the mouse after a lost release cancels the drag instead of saving it', async () => {
    const { wrapper, dispatch, press } = mountCards()

    wrapper.vm.rowDown(press, fern)
    window.dispatchEvent(
      new MouseEvent('mousemove', { clientX: 50, clientY: 50, buttons: 1 })
    )
    await vi.waitFor(() =>
      expect(wrapper.vm.dragAndDropDraggingRow).toEqual(fern)
    )
    window.dispatchEvent(
      new MouseEvent('mousemove', { clientX: 90, clientY: 90, buttons: 0 })
    )
    window.dispatchEvent(new MouseEvent('mouseup'))

    expect(dispatch).toHaveBeenCalledWith(
      'page/view/gallery/cancelRowDrag',
      expect.objectContaining({ row: fern })
    )
    expect(dispatch).not.toHaveBeenCalledWith(
      'page/view/gallery/stopRowDrag',
      expect.anything()
    )
    wrapper.unmount()
  })
  test('a left click without moving after a lost release cancels the drag', async () => {
    const { wrapper, dispatch, press } = mountCards()
    const sent = (action) =>
      dispatch.mock.calls.filter(
        ([type]) => type === `page/view/gallery/${action}`
      )

    press.target.addEventListener('mousedown', (e) =>
      wrapper.vm.rowDown(e, fern)
    )
    press.target.dispatchEvent(
      new MouseEvent('mousedown', { bubbles: true, clientX: 10, clientY: 10 })
    )
    window.dispatchEvent(
      new MouseEvent('mousemove', { clientX: 50, clientY: 50, buttons: 1 })
    )
    await vi.waitFor(() =>
      expect(wrapper.vm.dragAndDropDraggingRow).toEqual(fern)
    )
    window.dispatchEvent(new MouseEvent('mousedown', { button: 1 }))
    window.dispatchEvent(new MouseEvent('mouseup', { button: 1 }))
    expect(sent('cancelRowDrag')).toHaveLength(0)
    window.dispatchEvent(new MouseEvent('mousedown', { button: 0 }))
    window.dispatchEvent(new MouseEvent('mouseup', { button: 0 }))

    expect(sent('cancelRowDrag')).toHaveLength(1)
    expect(sent('stopRowDrag')).toHaveLength(0)
    wrapper.unmount()
  })
})
