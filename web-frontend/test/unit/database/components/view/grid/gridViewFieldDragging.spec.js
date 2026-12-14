import { expect, test, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import GridViewFieldDragging from '@baserow/modules/database/components/view/grid/GridViewFieldDragging'

const colour = { id: 1 }
const soil = { id: 2 }
const press = { clientX: 100, clientY: 10, preventDefault() {} }
const moveTo = (clientX, buttons) =>
  window.dispatchEvent(
    new MouseEvent('mousemove', { clientX, clientY: 10, buttons })
  )
const release = () => window.dispatchEvent(new MouseEvent('mouseup'))
const pressPage = (button) =>
  window.dispatchEvent(new MouseEvent('mousedown', { button }))

test('a header drag reorders only while the left button is held and leaves nothing behind', () => {
  const dispatch = vi.fn()
  const wrapper = mount(GridViewFieldDragging, {
    props: {
      view: {},
      fields: [colour, soil],
      readOnly: false,
      storePrefix: '',
      getScrollElement: () => ({
        getBoundingClientRect: () => ({ left: 0 }),
        scrollLeft: 0,
        scrollWidth: 1200,
        clientWidth: 600,
      }),
    },
    global: {
      mocks: {
        $store: { getters: { 'view/grid/getAllFieldOptions': {} }, dispatch },
      },
    },
  })
  const dragTo = (clientX, buttons) => {
    wrapper.vm.start(colour, press)
    moveTo(clientX, buttons)
  }

  dragTo(450, 4)
  release()
  wrapper.vm.start(colour, press)
  wrapper.vm.start(colour, press)
  release()
  moveTo(450, 1)
  release()
  wrapper.vm.start(colour, press)
  moveTo(450, 0)
  release()
  dragTo(450, 1)
  pressPage(0)
  release()
  expect(dispatch).not.toHaveBeenCalled()

  dragTo(450, 1)
  release()
  expect(dispatch).toHaveBeenCalledWith(
    'view/grid/updateSingleFieldOptionOrder',
    expect.objectContaining({ fieldToMove: colour, fromField: { id: soil.id } })
  )

  dragTo(590, 1)
  moveTo(590, 0)
  dragTo(590, 1)
  expect(wrapper.emitted('scroll')).toHaveLength(2)
  wrapper.unmount()
})
