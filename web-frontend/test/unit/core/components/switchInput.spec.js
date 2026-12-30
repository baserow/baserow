import { mount } from '@vue/test-utils'
import SwitchInput from '@baserow/modules/core/components/SwitchInput.vue'

describe('SwitchInput', () => {
  it('uses a non-submitting button and toggles once when its text is clicked', async () => {
    const wrapper = mount(SwitchInput, {
      props: { modelValue: false, value: true },
      slots: { default: 'Show labels' },
    })
    const button = wrapper.get('button[type="button"][role="switch"]')
    expect(button.attributes('aria-checked')).toBe('false')
    expect(button.text()).toBe('Show labels')

    await button.get('.switch__label').trigger('click')

    expect(wrapper.emitted('update:modelValue')).toEqual([[true]])
    expect(wrapper.emitted('input')).toEqual([[true]])
    expect(wrapper.emitted('click')).toHaveLength(1)

    // The parent can wait for confirmation before accepting the change.
    expect(button.attributes('aria-checked')).toBe('false')
    await wrapper.setProps({ modelValue: true })
    expect(button.attributes('aria-checked')).toBe('true')
    expect(button.classes()).toContain('switch--active')
  })

  it.each([' ', 'Enter'])(
    'honours a parent that already handles %j and cancels the native click',
    (key) => {
      const update = vi.fn()
      const wrapper = mount({
        components: { SwitchInput },
        setup: () => ({ update }),
        template: `
          <SwitchInput
            :model-value="false"
            @update:model-value="update"
            @keydown.enter.prevent="update(true)"
            @keydown.space.prevent="update(true)"
          >Show logo</SwitchInput>`,
      })
      const event = new KeyboardEvent('keydown', { key, cancelable: true })
      wrapper.get('button').element.dispatchEvent(event)
      expect(event.defaultPrevented).toBe(true)
      expect(update).toHaveBeenCalledExactlyOnceWith(true)
    }
  )

  it('keeps an explicit checkbox role when a mixed value becomes boolean', async () => {
    const wrapper = mount(SwitchInput, {
      props: { modelValue: null },
      attrs: { role: 'checkbox', 'aria-labelledby': 'permissions' },
    })
    expect(wrapper.attributes('aria-checked')).toBe('mixed')

    await wrapper.setProps({ modelValue: true })
    expect(wrapper.attributes('role')).toBe('checkbox')
    expect(wrapper.attributes('aria-checked')).toBe('true')
    expect(wrapper.attributes('aria-labelledby')).toBe('permissions')
  })

  it.each([' ', 'Enter'])(
    'leaves %j to native button activation inside a form',
    (key) => {
      const submit = vi.fn()
      const shortcut = vi.fn()
      const wrapper = mount({
        components: { SwitchInput },
        setup: () => ({ submit, shortcut }),
        template: `
          <form @submit.prevent="submit" @keydown="shortcut">
            <SwitchInput :value="false">Share</SwitchInput>
          </form>`,
      })
      const toggle = wrapper.getComponent(SwitchInput)
      const keydown = new KeyboardEvent('keydown', {
        key,
        bubbles: true,
        cancelable: true,
      })
      toggle.element.dispatchEvent(keydown)
      expect(keydown.defaultPrevented).toBe(false)
      expect(shortcut).not.toHaveBeenCalled()
      expect(toggle.emitted('input')).toBeUndefined()

      // happy-dom does not generate the browser's click from the key press.
      toggle.element.click()
      expect(toggle.emitted('input')).toEqual([[true]])
      expect(submit).not.toHaveBeenCalled()
    }
  )

  it.each([
    [0, true],
    [2, false],
    [null, true],
    [undefined, true],
  ])(
    'exposes %s as mixed and keeps the legacy toggle value',
    async (value, next) => {
      const wrapper = mount(SwitchInput, {
        props: { value, small: true },
        attrs: { 'aria-label': 'Read access' },
      })

      const button = wrapper.get('button[role="checkbox"]')
      expect(button.attributes('aria-label')).toBe('Read access')
      expect(button.attributes('aria-checked')).toBe('mixed')
      expect(button.classes()).toContain('switch--indeterminate')
      expect(button.classes()).toContain('switch--small')

      await button.trigger('click')
      expect(wrapper.emitted('input')).toEqual([[next]])
      expect(wrapper.emitted('update:modelValue')).toEqual([[next]])
    }
  )

  it('leaves locked feature clicks available to the switch and its parent without toggling', async () => {
    const parentClick = vi.fn()
    const wrapper = mount({
      components: { SwitchInput },
      setup: () => ({ parentClick }),
      template: `
        <div @click="parentClick">
          <SwitchInput disabled :value="true" tabindex="0" aria-disabled="false">
            Two-way sync
          </SwitchInput>
        </div>`,
    })
    const toggle = wrapper.getComponent(SwitchInput)
    expect(toggle.classes()).toContain('switch--disabled')
    expect(toggle.attributes('aria-disabled')).toBe('true')
    expect(toggle.attributes('tabindex')).toBe('-1')

    await toggle.get('.switch__label').trigger('click')
    expect(toggle.emitted('input')).toBeUndefined()
    expect(toggle.emitted('update:modelValue')).toBeUndefined()
    expect(toggle.emitted('click')).toHaveLength(1)
    expect(parentClick).toHaveBeenCalledExactlyOnceWith(
      toggle.emitted('click')[0][0]
    )
  })

  it('lets a click listener stop the original event before it reaches a clickable row', async () => {
    const parentClick = vi.fn()
    const wrapper = mount({
      components: { SwitchInput },
      setup: () => ({ parentClick }),
      template: `
        <div @click="parentClick">
          <SwitchInput :value="true" @click.stop>Filter</SwitchInput>
        </div>`,
    })
    const toggle = wrapper.getComponent(SwitchInput)
    await toggle.trigger('click')
    expect(toggle.emitted('input')).toEqual([[false]])
    expect(parentClick).not.toHaveBeenCalled()
  })
})
