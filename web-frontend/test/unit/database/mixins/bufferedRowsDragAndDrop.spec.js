import { afterEach, describe, expect, test, vi } from 'vitest'
import { h } from 'vue'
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
  const errors = []
  const onError = (event) => errors.push(event.error)

  afterEach(() => {
    window.removeEventListener('error', onError)
    errors.length = 0
  })

  test.each([true, false])(
    'a press whose release never arrived leaves no handler behind (read only: %s)',
    (readOnly) => {
      window.addEventListener('error', onError)
      const wrapper = mount(Cards, {
        attachTo: document.body,
        global: {
          mocks: {
            $store: { getters: { 'page/view/gallery/getDraggingRow': null } },
          },
        },
      })
      const target = wrapper.find('.card').element
      const press = { button: 0, target, clientX: 10, clientY: 10 }
      const fern = { id: 1 }
      const moss = { id: 2 }

      wrapper.vm.rowDown({ ...press, preventDefault() {} }, fern, readOnly)
      wrapper.vm.rowDown({ ...press, preventDefault() {} }, moss, readOnly)
      window.dispatchEvent(new MouseEvent('mouseup'))
      window.dispatchEvent(
        new MouseEvent('mousemove', { clientX: 50, clientY: 50 })
      )
      window.dispatchEvent(new MouseEvent('mouseup'))

      expect(wrapper.vm.clicked).toEqual([moss])
      expect(errors).toEqual([])
      wrapper.unmount()
    }
  )
})
