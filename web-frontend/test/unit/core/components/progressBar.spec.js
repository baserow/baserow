import { mount } from '@vue/test-utils'
import ProgressBar from '@baserow/modules/core/components/ProgressBar'

describe('ProgressBar.vue', () => {
  it('renders the progress bar', () => {
    const wrapper = mount(ProgressBar)
    expect(wrapper.find('.progress-bar').exists()).toBe(true)
  })

  it('sets the correct width based on the value prop', () => {
    const value = 72
    const wrapper = mount(ProgressBar, {
      propsData: {
        value,
      },
    })

    const progressBar = wrapper.find('.progress-bar__inner')
    expect(progressBar.attributes('style')).toContain(`width: ${value}%`)
  })

  it('shows the value when the showValue prop is true', () => {
    const value = 72
    const wrapper = mount(ProgressBar, {
      propsData: {
        value,
        showValue: true,
      },
    })

    expect(wrapper.text()).toContain(`${value}%`)
  })

  it('does not show the value when the showValue prop is false', () => {
    const value = 72
    const wrapper = mount(ProgressBar, {
      propsData: {
        value,
        showValue: false,
      },
    })

    expect(wrapper.text()).not.toContain(`${value}%`)
  })

  it('replaces the percentage with the status when the browser translated the page', async () => {
    const wrapper = mount(ProgressBar, {
      props: { value: 100, showValue: true, status: 'Loading' },
    })
    const statusText = wrapper.find('.progress-bar__status-text')
    expect(statusText.text()).toBe('100% Loading')

    const texts = [...statusText.element.childNodes]
    const firstVisibleText = texts.findIndex((text) => text.data.trim())
    const font = document.createElement('font')
    font.append(...texts.slice(firstVisibleText))
    statusText.element.append(font)
    await wrapper.setProps({ showValue: false, status: 'Parsing' })

    expect(statusText.text()).toBe('Parsing')
  })

  // Add more tests as needed...
})
