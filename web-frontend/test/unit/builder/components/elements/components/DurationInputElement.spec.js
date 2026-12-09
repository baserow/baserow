import { nextTick, reactive } from 'vue'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import DurationInputElement from '@baserow/modules/builder/components/elements/components/DurationInputElement.vue'

describe('DurationInputElement', () => {
  let store = null
  let page = null
  let element = null

  beforeEach(() => {
    store = useNuxtApp().$store
  })

  const mountDurationInput = ({
    durationFormat = 'h:mm',
    defaultValue = '',
    placeholder = '',
    required = false,
  } = {}) => {
    page = reactive({ id: 1, elements: [] })
    const builder = { id: 1, theme: { primary_color: '#ccc' }, pages: [page] }
    const workspace = {}
    const mode = 'public'
    element = reactive({
      id: 42,
      type: 'duration_input',
      duration_format: durationFormat,
      default_value: { formula: defaultValue },
      label: { formula: '' },
      placeholder: { formula: placeholder },
      required,
      page_id: page.id,
      styles: {},
    })

    store.dispatch('element/forceCreate', { page, element })

    return mountSuspended(DurationInputElement, {
      props: { element },
      global: {
        provide: {
          builder,
          currentPage: page,
          elementPage: page,
          mode,
          applicationContext: { builder, page, mode },
          element,
          workspace,
        },
      },
    })
  }

  test('rewrites a readable duration in the format on blur', async () => {
    const wrapper = await mountDurationInput()
    try {
      await wrapper.get('input').setValue('90')
      expect(wrapper.get('input').element.value).toBe('90')

      await wrapper.get('input').trigger('blur')
      expect(wrapper.get('input').element.value).toBe('1:30')
      expect(
        store.getters['formData/getElementFormEntry'](page, '42').value
      ).toBe(5400)
    } finally {
      wrapper.unmount()
    }
  })

  test('keeps unreadable text and shows an inline error', async () => {
    const wrapper = await mountDurationInput()
    try {
      await wrapper.get('input').setValue('abc')
      await wrapper.get('input').trigger('blur')
      expect(wrapper.get('input').element.value).toBe('abc')
      expect(wrapper.text()).toContain(
        'durationInputElementForm.invalidDurationError'
      )

      await wrapper.get('input').setValue('')
      expect(wrapper.text()).not.toContain(
        'durationInputElementForm.invalidDurationError'
      )
    } finally {
      wrapper.unmount()
    }
  })

  test('shows the required error when empty and accepts 0:00', async () => {
    const wrapper = await mountDurationInput({ required: true })
    try {
      await wrapper.get('input').trigger('blur')
      expect(wrapper.text()).toContain('error.requiredField')

      await wrapper.get('input').setValue('0:00')
      await wrapper.get('input').trigger('blur')
      expect(wrapper.text()).not.toContain('error.requiredField')
      expect(
        store.getters['formData/getElementFormEntry'](page, '42').value
      ).toBe(0)
    } finally {
      wrapper.unmount()
    }
  })

  test('does not accept a sign with no digits as a duration', async () => {
    const wrapper = await mountDurationInput({ required: true })
    try {
      await wrapper.get('input').setValue('-')
      await wrapper.get('input').trigger('blur')
      expect(wrapper.get('input').element.value).toBe('-')
      expect(wrapper.text()).toContain(
        'durationInputElementForm.invalidDurationError'
      )
      const entry = store.getters['formData/getElementFormEntry'](page, '42')
      expect(entry.value).toBe('-')
      expect(entry.isValid).toBe(false)

      await wrapper.get('input').setValue('-1:30')
      expect(wrapper.text()).not.toContain(
        'durationInputElementForm.invalidDurationError'
      )
    } finally {
      wrapper.unmount()
    }
  })

  test('shows the out of range error for a too large duration', async () => {
    const wrapper = await mountDurationInput()
    try {
      await wrapper.get('input').setValue('24000000000:01')
      await wrapper.get('input').trigger('blur')
      expect(wrapper.text()).toContain(
        'durationInputElementForm.overflowDurationError'
      )

      await wrapper.get('input').setValue('1:30')
      expect(wrapper.text()).not.toContain(
        'durationInputElementForm.overflowDurationError'
      )
    } finally {
      wrapper.unmount()
    }
  })

  test.each([
    ['h:mm', "'1:30'", '1:30'],
    ['h:mm', '5400', '1:30'],
    ['h:mm:ss', '5400', '1:30:00'],
    ['h:mm', '', ''],
  ])(
    'renders with format %s the default value %p as %p',
    async (durationFormat, defaultValue, expected) => {
      const wrapper = await mountDurationInput({ durationFormat, defaultValue })
      try {
        expect(wrapper.get('input').element.value).toBe(expected)
      } finally {
        wrapper.unmount()
      }
    }
  )

  test('rewrites the text when the duration format changes', async () => {
    const wrapper = await mountDurationInput({ defaultValue: '5400' })
    try {
      expect(wrapper.get('input').element.value).toBe('1:30')

      element.duration_format = 'h:mm:ss'
      await nextTick()
      expect(wrapper.get('input').element.value).toBe('1:30:00')
      expect(
        store.getters['formData/getElementFormEntry'](page, '42').value
      ).toBe(5400)
    } finally {
      wrapper.unmount()
    }
  })

  test.each([
    ['h:mm', '', '1:23'],
    ['h:mm:ss.sss', '', '1:23:40.000'],
    ['h:mm', "'e.g. 2:00'", 'e.g. 2:00'],
  ])(
    'renders a %p duration input with placeholder formula %p as %p',
    async (durationFormat, placeholder, expected) => {
      const wrapper = await mountDurationInput({ durationFormat, placeholder })
      try {
        expect(wrapper.get('input').attributes('placeholder')).toBe(expected)
      } finally {
        wrapper.unmount()
      }
    }
  )
})
