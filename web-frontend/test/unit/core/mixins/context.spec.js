import { describe, expect, test, vi } from 'vitest'
import { h } from 'vue'
import { mount } from '@vue/test-utils'
import context from '@baserow/modules/core/mixins/context'

const hide = vi.fn()
const Context = { methods: { hide }, render: () => h('div') }

function mountWithContext(withRef = true) {
  return mount({
    mixins: [context],
    render: () => h('div', [h(Context, withRef ? { ref: 'context' } : {})]),
  })
}

describe('context mixin', () => {
  test('hides the context', () => {
    mountWithContext().vm.hide()
    expect(hide).toHaveBeenCalled()
  })

  test('hiding after the component is unmounted does nothing', () => {
    // For example when a request awaited before hiding finishes after the
    // context was closed.
    const wrapper = mountWithContext()
    wrapper.unmount()
    hide.mockClear()

    expect(() => wrapper.vm.hide()).not.toThrow()
    expect(hide).not.toHaveBeenCalled()
  })

  test('still throws when a mounted component has no context ref', () => {
    expect(() => mountWithContext(false).vm.hide()).toThrow(
      'Missing context ref in this component'
    )
  })
})
