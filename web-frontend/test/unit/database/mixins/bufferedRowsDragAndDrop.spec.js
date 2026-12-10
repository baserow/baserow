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
    const dispatch = vi.fn((action) => {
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
})
