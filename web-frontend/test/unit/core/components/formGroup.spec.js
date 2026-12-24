import { mountSuspended } from '@nuxt/test-utils/runtime'

import { createSSRApp, h, nextTick, ref } from 'vue'
import { renderToString } from 'vue/server-renderer'
import FormElement from '@baserow/modules/core/components/FormElement.vue'
import FormInput from '@baserow/modules/core/components/FormInput.vue'
import FormTextarea from '@baserow/modules/core/components/FormTextarea.vue'
import ButtonText from '@baserow/modules/core/components/ButtonText'
import Modal from '@baserow/modules/core/components/Modal'
import Context from '@baserow/modules/core/components/Context'
import Dropdown from '@baserow/modules/core/components/Dropdown'
import FormGroup from '@baserow/modules/core/components/FormGroup.vue'

describe('FormGroup.vue', () => {
  it('includes the visible optional marker until the field becomes required', async () => {
    const wrapper = await mountSuspended(FormGroup, {
      props: { label: 'Username' },
      slots: { default: () => h(FormInput), 'after-label': 'Edit' },
    })
    const input = wrapper.get('input')
    const name = () =>
      input
        .attributes('aria-labelledby')
        .split(' ')
        .map((id) => wrapper.get('#' + id).text())
    expect(name()).toEqual([
      'Username',
      wrapper.get('.control__required').text(),
    ])
    await wrapper.setProps({ required: true })
    expect(name()).toEqual(['Username'])
  })

  it('does not leave a label pointing to an absent editor', async () => {
    const visible = ref(false)
    const wrapper = await mountSuspended(FormGroup, {
      props: { label: 'Password' },
      slots: { default: () => visible.value && h(FormInput) },
    })
    const label = wrapper.get('label')
    expect(label.attributes('for')).toBeUndefined()
    visible.value = true
    await nextTick()
    expect(label.attributes('for')).toBe(wrapper.get('input').attributes('id'))
    visible.value = false
    await nextTick()
    expect(label.attributes('for')).toBeUndefined()
  })

  it('keeps the after-label action independent when the last input disappears', async () => {
    const rows = ref(0)
    const wrapper = await mountSuspended(FormGroup, {
      props: { label: 'File types', required: true },
      slots: {
        'after-label': () =>
          h(ButtonText, { onClick: () => rows.value++ }, () => 'Add file type'),
        default: () => rows.value > 0 && h(FormInput),
      },
    })
    const label = wrapper.get('label')
    const button = wrapper.get('button')
    expect(label.element.contains(button.element)).toBe(false)
    await label.trigger('click')
    expect(rows.value).toBe(0)
    await button.trigger('click')
    expect(rows.value).toBe(1)
    expect(label.attributes('for')).toBe(wrapper.get('input').attributes('id'))
    rows.value = 0
    await nextTick()
    expect(label.attributes('for')).toBeUndefined()
    await label.trigger('click')
    expect(rows.value).toBe(0)
  })

  it('keeps a teleported modal independent of its opener and preserves local groups', async () => {
    const modal = ref(null)
    const wrapper = await mountSuspended(FormGroup, {
      props: {
        label: 'Data source',
        helperText: 'Choose a source',
        errorMessage: 'Missing source',
      },
      slots: {
        default: () =>
          h(
            Modal,
            { ref: modal },
            {
              default: () => [
                h(Dropdown),
                h(
                  FormGroup,
                  { label: 'Name', helperText: 'Local hint', required: true },
                  {
                    default: () => h(FormInput),
                  }
                ),
              ],
            }
          ),
      },
      global: { stubs: { Teleport: false } },
    })
    modal.value.show()
    await nextTick()
    const dialog = document.body.querySelector('.modal__box')
    expect(wrapper.element.contains(dialog)).toBe(false)
    expect(wrapper.get('label').attributes('for')).toBeUndefined()
    const dropdown = dialog.querySelector('.dropdown')
    const checkIsolation = (element) => {
      for (const attr of [
        'aria-labelledby',
        'aria-describedby',
        'aria-invalid',
      ]) {
        expect(element.hasAttribute(attr)).toBe(false)
      }
    }
    checkIsolation(dropdown)
    dropdown.focus()
    await nextTick()
    const search = dialog.querySelector('.select__search-input')
    expect(document.activeElement).toBe(search)
    checkIsolation(search)
    const name = dialog.querySelector('.form-input__input')
    const text = (attr) =>
      document.getElementById(name.getAttribute(attr)).textContent.trim()
    expect(text('aria-labelledby')).toBe('Name')
    expect(text('aria-describedby')).toBe('Local hint')
    expect(name.hasAttribute('aria-invalid')).toBe(false)
    modal.value.hide()
    wrapper.unmount()
  })

  it('isolates a teleported menu from the opener’s label, hint and error', async () => {
    const context = ref(null)
    const wrapper = await mountSuspended(FormGroup, {
      props: {
        label: 'Website',
        helperText: 'Use a URL',
        errorMessage: 'Invalid URL',
      },
      slots: {
        default: () => [
          h(FormInput),
          h(
            Context,
            { ref: context },
            {
              default: () => [
                h(FormGroup, null, {
                  default: () => h(FormInput, { 'aria-label': 'Name' }),
                }),
                h(FormGroup, null, {
                  default: () => h(Dropdown, { 'aria-label': 'Field type' }),
                }),
              ],
            }
          ),
        ],
      },
      global: { stubs: { Teleport: false } },
    })
    const opener = wrapper.get('input')
    await context.value.show(opener.element)
    await nextTick()
    const menu = document.body.querySelector('.context')
    expect(wrapper.element.contains(menu)).toBe(false)
    const name = menu.querySelector('.form-input__input')
    const type = menu.querySelector('.dropdown')
    name.focus()
    expect(document.activeElement).toBe(name)
    expect(name.getAttribute('aria-label')).toBe('Name')
    type.focus()
    await nextTick()
    const search = menu.querySelector('.select__search-input')
    expect(document.activeElement).toBe(search)
    expect(search.getAttribute('aria-label')).toBe('Field type')
    for (const input of [name, type, search]) {
      expect(input.hasAttribute('aria-labelledby')).toBe(false)
      expect(input.hasAttribute('aria-invalid')).toBe(false)
      expect(input.hasAttribute('aria-describedby')).toBe(false)
    }
    expect(opener.attributes('aria-invalid')).toBe('true')
    wrapper.unmount()
  })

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

  it('retargets a parent label when a nested group gains or loses its own name', async () => {
    const name = ref(null)
    const wrapper = await mountSuspended({
      render: () =>
        h(
          FormGroup,
          { label: 'Parent', helperText: 'Outer hint' },
          {
            default: () => [
              h(
                FormGroup,
                { label: name.value, helperText: 'Inner hint' },
                {
                  default: () => h(FormInput),
                }
              ),
              h(FormTextarea),
            ],
          }
        ),
    })
    const input = wrapper.get('input')
    const first = input.attributes('id')
    const second = wrapper.get('textarea').attributes('id')
    const labels = () =>
      wrapper.findAll('label').map((label) => label.attributes('for'))
    const hints = () =>
      input
        .attributes('aria-describedby')
        .split(' ')
        .map((id) => wrapper.get('#' + id).text())
    expect(labels()).toEqual([first])
    expect(hints()).toEqual(['Outer hint', 'Inner hint'])
    name.value = 'Child'
    await nextTick()
    expect(labels()).toEqual([second, first])
    expect(hints()).toEqual(['Inner hint'])
    name.value = null
    await nextTick()
    expect(labels()).toEqual([first])
    expect(input.attributes('id')).toBe(first)
    expect(wrapper.get('textarea').attributes('id')).toBe(second)
  })

  it('shares hints but limits validation to the invalid sibling', async () => {
    const invalid = ref(true)
    const wrapper = await mountSuspended({
      render: () =>
        h(
          FormGroup,
          {
            label: 'Address',
            helperText: 'Shipping',
            errorMessage: 'Missing part',
          },
          {
            default: () => [
              h(FormInput, { error: invalid.value, 'aria-label': 'Street' }),
              h(FormTextarea, { error: !invalid.value, 'aria-label': 'City' }),
            ],
          }
        ),
    })
    const hint = wrapper.get('.control__helper-text').attributes('id')
    const error = wrapper.get('.control__messages--error').attributes('id')
    for (const [valid, invalidField] of [
      ['textarea', 'input'],
      ['input', 'textarea'],
    ]) {
      expect(wrapper.get(valid).attributes('aria-invalid')).toBeUndefined()
      expect(wrapper.get(valid).attributes('aria-describedby')).toBe(hint)
      expect(wrapper.get(invalidField).attributes('aria-invalid')).toBe('true')
      expect(wrapper.get(invalidField).attributes('aria-describedby')).toBe(
        [hint, error].join(' ')
      )
      invalid.value = false
      await nextTick()
    }
  })
})
