import { mountSuspended } from '@nuxt/test-utils/runtime'
import ButtonIcon from '@baserow/modules/core/components/ButtonIcon'
import ButtonFloating from '@baserow/modules/core/components/ButtonFloating'
import Modal from '@baserow/modules/core/components/Modal'

describe('Icon actions', () => {
  it.each([ButtonIcon, ButtonFloating])(
    'activates once without submitting and keeps its name while loading',
    async (component) => {
      const form = document.createElement('form')
      const submit = vi.fn((event) => event.preventDefault())
      const click = vi.fn()
      form.addEventListener('submit', submit)
      document.body.appendChild(form)
      const wrapper = await mountSuspended(component, {
        attachTo: form,
        props: { icon: 'iconoir-plus' },
        attrs: { 'aria-label': 'Add row', onClick: click },
      })

      try {
        expect(wrapper.element.tagName).toBe('BUTTON')
        expect(wrapper.attributes('type')).toBe('button')
        expect(wrapper.get('i').attributes('aria-hidden')).toBe('true')
        wrapper.element.click()
        expect(click).toHaveBeenCalledOnce()
        expect(submit).not.toHaveBeenCalled()

        await wrapper.setProps({ loading: true })
        expect(wrapper.attributes('aria-label')).toBe('Add row')
        expect(wrapper.find('i').exists()).toBe(false)
        expect(wrapper.element.disabled).toBe(true)
        wrapper.element.click()
        await wrapper.setProps({ loading: false, disabled: true })
        wrapper.element.click()
        expect(click).toHaveBeenCalledOnce()
      } finally {
        wrapper.unmount()
        form.remove()
      }
    }
  )

  it('keeps link attributes and modified clicks for real destinations', async () => {
    const wrapper = await mountSuspended(ButtonIcon, {
      props: { tag: 'a', href: '/report', target: '_blank', rel: 'noopener' },
      attrs: { 'aria-label': 'View report' },
    })
    expect(wrapper.element.tagName).toBe('A')
    expect(wrapper.attributes()).toMatchObject({
      href: '/report',
      target: '_blank',
      rel: 'noopener',
      'aria-label': 'View report',
    })
    expect(wrapper.attributes('type')).toBeUndefined()
    const click = new MouseEvent('click', { ctrlKey: true, cancelable: true })
    wrapper.element.dispatchEvent(click)
    expect(click.defaultPrevented).toBe(false)
    for (const state of ['disabled', 'loading']) {
      await wrapper.setProps({ [state]: true })
      expect(wrapper.element.tagName).toBe('BUTTON')
      expect(wrapper.attributes('href')).toBeUndefined()
      expect(wrapper.attributes('aria-label')).toBe('View report')
      expect(wrapper.element.disabled).toBe(true)
      await wrapper.setProps({ [state]: false })
      expect(wrapper.attributes('href')).toBe('/report')
    }
    await wrapper.setProps({ href: null })
    expect(wrapper.element.tagName).toBe('BUTTON')
    expect(wrapper.attributes('type')).toBe('button')
  })

  it.each([false, true])(
    'names modal controls with sidebar=%s',
    async (sidebar) => {
      const wrapper = await mountSuspended(Modal, {
        props: {
          keepContent: true,
          rightSidebar: sidebar,
          collapsibleRightSidebar: sidebar,
        },
      })
      expect(wrapper.get('button.modal__close').attributes()).toMatchObject({
        type: 'button',
        'aria-label': 'action.close',
      })
      if (sidebar) {
        const collapse = wrapper.get('button.modal__collapse')
        expect(collapse.attributes('aria-expanded')).toBe('true')
        await collapse.trigger('click')
        expect(wrapper.get('.modal__collapse').attributes()).toMatchObject({
          'aria-expanded': 'false',
          'aria-label': 'modal.expandSidebar',
        })
      }
      await wrapper.setProps({ canClose: false })
      expect(wrapper.find('.modal__close').exists()).toBe(false)
    }
  )
})
