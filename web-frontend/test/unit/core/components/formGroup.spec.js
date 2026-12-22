import { mountSuspended } from '@nuxt/test-utils/runtime'

import { createSSRApp, h, nextTick, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FormElement from '@baserow/modules/core/components/FormElement.vue'
import FormInput from '@baserow/modules/core/components/FormInput.vue'
import FormTextarea from '@baserow/modules/core/components/FormTextarea.vue'
import FormGroup from '@baserow/modules/core/components/FormGroup.vue'

describe('FormGroup.vue', () => {
  it('renders the helper text when provided', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      props: {
        helperText: 'This is helper text',
      },
    })

    expect(wrapper.find('.control__helper-text').text()).toBe(
      'This is helper text'
    )
  })

  it('renders the error slot when error prop is true', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      props: {
        error: true,
      },
      slots: {
        error: '<div>This is an error message</div>',
      },
    })

    expect(wrapper.find('.control__messages--error').exists()).toBe(true)
    expect(wrapper.find('.control__messages--error').text()).toBe(
      'This is an error message'
    )
  })

  it('does not render the error slot when error prop is false', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      props: {
        error: false,
      },
      slots: {
        error: '<div>This is an error message</div>',
      },
    })

    expect(wrapper.find('.control__messages--error').exists()).toBe(false)
  })
  it('renders the warning slot when provided', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      slots: {
        warning: '<div>This is a warning message</div>',
      },
    })

    expect(wrapper.find('.control__messages--warning').exists()).toBe(true)
    expect(wrapper.find('.control__messages--warning').text()).toBe(
      'This is a warning message'
    )
  })

  it('renders the helper slot when provided', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      slots: {
        helper: '<div>This is helper slot content</div>',
      },
    })

    expect(wrapper.find('.control__helper-text').exists()).toBe(true)
    expect(wrapper.find('.control__helper-text').text()).toContain(
      'This is helper slot content'
    )
  })

  it('renders the default slot content', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      slots: {
        default: '<div>This is default slot content</div>',
      },
    })

    expect(wrapper.find('.control__elements').exists()).toBe(true)
    expect(wrapper.find('.control__elements').text()).toBe(
      'This is default slot content'
    )
  })

  it('merges caller descriptions and removes only the error after correction', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      props: {
        label: 'Address',
        required: true,
        errorMessage: 'Invalid address',
      },
      slots: {
        default: () =>
          h(FormInput, {
            id: 'address',
            'aria-describedby': 'external external',
            errorDescriptionId: 'external',
          }),
        helper: 'Street and number',
        warning: 'Public',
      },
    })
    const input = wrapper.get('input')
    expect(wrapper.get('label').attributes('for')).toBe('address')
    expect(wrapper.findAll('#address')).toHaveLength(1)
    expect(input.attributes('id')).toBe('address')
    const helper = wrapper.get('.control__helper-text').attributes('id')
    const warning = wrapper.get('.control__messages--warning').attributes('id')
    const error = wrapper.get('.control__messages--error').attributes('id')
    expect(input.attributes('aria-describedby')).toBe(
      `external ${helper} ${error} ${warning}`
    )
    expect(input.attributes('aria-invalid')).toBe('true')
    await wrapper.setProps({ errorMessage: '' })
    expect(input.attributes('aria-invalid')).toBeUndefined()
    expect(input.attributes('aria-describedby')).toBe(
      `external ${helper} ${warning}`
    )
    expect(wrapper.find(`#${error}`).exists()).toBe(false)
  })

  it('keeps the names and IDs of siblings stable through SSR, hydration and removal', async () => {
    const showFirst = ref(true)
    const app = () =>
      createSSRApp({
        render: () =>
          h(
            FormGroup,
            { label: 'Address', required: true, helperText: 'Shipping' },
            {
              default: () => [
                showFirst.value && h(FormInput, { 'aria-label': 'Street' }),
                h(FormTextarea),
              ],
            }
          ),
      }).component('FormElement', FormElement)
    const container = document.createElement('div')
    container.innerHTML = await renderToString(app())
    const first = container.querySelector('input')
    const second = container.querySelector('textarea')
    const ids = [first.id, second.id]
    expect(new Set(ids).size).toBe(2)
    expect(ids).not.toContain('')
    expect(first.getAttribute('aria-label')).toBe('Street')
    expect(first.hasAttribute('aria-labelledby')).toBe(false)
    expect(
      container.querySelector('#' + second.getAttribute('aria-labelledby'))
        .textContent
    ).toBe('Address')
    expect(container.querySelector('label').htmlFor).toBe(first.id)
    expect(second.getAttribute('aria-describedby')).toBe(
      first.getAttribute('aria-describedby')
    )
    const client = app()
    client.mount(container)
    await nextTick()
    expect([first.id, second.id]).toEqual(ids)
    showFirst.value = false
    await nextTick()
    expect(container.querySelector('textarea').id).toBe(ids[1])
    expect(container.querySelector('label').htmlFor).toBe(ids[1])
    client.unmount()
  })

  it('keeps block-level slot content inside its description after SSR parsing', async () => {
    const app = () =>
      createSSRApp({
        render: () =>
          h(
            FormGroup,
            { label: 'Street', required: true, error: true },
            {
              default: () => h(FormInput, { id: 'street' }),
              helper: () => h('div', 'Include the number'),
              error: () => h('div', 'Street is required'),
            }
          ),
      }).component('FormElement', FormElement)
    const container = document.createElement('div')
    container.innerHTML = await renderToString(app())
    const input = container.querySelector('#street')
    const ids = input.getAttribute('aria-describedby').split(' ')
    expect(
      ids.map((id) => container.querySelector('#' + id).textContent.trim())
    ).toEqual(['Include the number', 'Street is required'])
    const client = app()
    client.mount(container)
    await nextTick()
    expect(container.querySelector('input')).toBe(input)
    expect(container.querySelector('label').htmlFor).toBe('street')
    expect(input.getAttribute('aria-describedby')).toBe(ids.join(' '))
    client.unmount()
  })

  it('updates conditional hints and keeps the slot label separate from actions', async () => {
    const showHint = ref(false)
    const wrapper = await mountSuspended({
      render: () =>
        h(
          FormGroup,
          {},
          {
            label: () => 'Account',
            'after-label': () => 'Reset',
            default: () => h(FormInput),
            ...(showHint.value && { helper: () => 'Use your e-mail' }),
          }
        ),
    })
    const input = wrapper.get('input')
    expect(wrapper.get('#' + input.attributes('aria-labelledby')).text()).toBe(
      'Account'
    )
    expect(input.attributes('aria-describedby')).toBeUndefined()
    showHint.value = true
    await nextTick()
    expect(wrapper.get('#' + input.attributes('aria-describedby')).text()).toBe(
      'Use your e-mail'
    )
    showHint.value = false
    await nextTick()
    expect(input.attributes('aria-describedby')).toBeUndefined()
  })
})
