import { mountSuspended } from '@nuxt/test-utils/runtime'
import ABLink from '@baserow/modules/builder/components/elements/baseComponents/ABLink.vue'
import ABModal from '@baserow/modules/builder/components/elements/baseComponents/ABModal.vue'

describe('ABModal', () => {
  let wrapper = null

  afterEach(async () => {
    wrapper?.unmount()
    wrapper = null
    await useNuxtApp().$store.dispatch('page/setDeviceTypeSelected', 'desktop')
  })

  const mountModal = async (open) => {
    wrapper = await mountSuspended(ABModal, {
      props: { open },
      slots: { default: '<p class="modal-test-content">Content</p>' },
      attachTo: document.body,
    })
    return wrapper
  }

  test('displays its content only when it is open', async () => {
    await mountModal(false)
    expect(document.querySelector('.modal-test-content')).toBeNull()

    await wrapper.setProps({ open: true })
    expect(document.querySelector('.modal-test-content')).not.toBeNull()
    expect(document.body.classList.contains('prevent-scroll')).toBe(true)

    await wrapper.setProps({ open: false })
    expect(document.body.classList.contains('prevent-scroll')).toBe(false)
  })

  test('asks to close with the close button and the Escape key', async () => {
    await mountModal(true)

    document.querySelector('.ab-modal__close').click()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))

    expect(wrapper.emitted('close')).toHaveLength(2)
  })

  test('stays open when the Escape key was handled by a dropdown', async () => {
    await mountModal(true)

    const event = new KeyboardEvent('keydown', {
      key: 'Escape',
      cancelable: true,
    })
    event.preventDefault()
    window.dispatchEvent(event)

    expect(wrapper.emitted('close')).toBeUndefined()
  })

  test.each(['desktop', 'tablet', 'smartphone'])(
    'has a modifier class for the %s device',
    async (deviceType) => {
      await useNuxtApp().$store.dispatch(
        'page/setDeviceTypeSelected',
        deviceType
      )
      await mountModal(true)

      expect(document.querySelector('.ab-modal').className).toBe(
        `ab-modal ab-modal--${deviceType}`
      )
    }
  )
})

describe('ABLink with the modal target', () => {
  const mountLink = (builderPageModal, url = '/rows/12') =>
    mountSuspended(ABLink, {
      props: { url, target: 'modal' },
      slots: { default: 'Open' },
      global: { provide: { mode: 'public', builderPageModal } },
    })

  test('acts as a button opening its URL in the page modal', async () => {
    const builderPageModal = { open: vi.fn(), close: vi.fn() }
    const wrapper = await mountLink(builderPageModal)
    const push = vi.spyOn(wrapper.vm.$router, 'push')

    // It looks like a link but has no address a click could follow before
    // the page is interactive.
    expect(wrapper.html()).toMatchInlineSnapshot(
      `"<a class="ab-link" role="button" tabindex="0" aria-haspopup="dialog">Open</a>"`
    )
    await wrapper.find('a').trigger('click')

    expect(builderPageModal.open).toHaveBeenCalledWith('/rows/12')
    expect(push).not.toHaveBeenCalled()
  })

  test('opens the page modal with the keyboard like a button', async () => {
    const builderPageModal = { open: vi.fn(), close: vi.fn() }
    const wrapper = await mountLink(builderPageModal)

    await wrapper.find('a').trigger('keydown', { key: 'Enter' })
    await wrapper.find('a').trigger('keydown', { key: ' ' })

    expect(builderPageModal.open).toHaveBeenCalledTimes(2)
  })

  test('navigates to its URL where there is no page modal', async () => {
    const wrapper = await mountLink(null)
    const push = vi.spyOn(wrapper.vm.$router, 'push').mockResolvedValue()

    await wrapper.find('a').trigger('click')

    expect(push).toHaveBeenCalledWith('/rows/12')
  })

  test('stays a link to an external URL', async () => {
    const wrapper = await mountLink(null, 'https://example.com')

    expect(wrapper.find('a').attributes('href')).toBe('https://example.com')
  })
})
