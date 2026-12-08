import { mountSuspended } from '@nuxt/test-utils/runtime'
import { reactive, nextTick } from 'vue'
import FileInputElement from '@baserow_enterprise/builder/components/elements/FileInputElement.vue'

describe('FileInputElement', () => {
  let wrapper

  afterEach(() => {
    wrapper?.unmount()
  })

  const mountFileInput = async (allowedFiletypes, overrides = {}) => {
    const page = reactive({ id: 1, elements: [] })
    const builder = { id: 1, theme: {}, pages: [page] }
    const mode = 'public'
    const element = {
      id: 42,
      type: 'input_file',
      page_id: page.id,
      label: { formula: '' },
      help_text: { formula: '' },
      default_url: { formula: '' },
      default_name: { formula: '' },
      required: false,
      multiple: false,
      preview: false,
      max_filesize: 5,
      allowed_filetypes: allowedFiletypes,
      styles: {},
      ...overrides,
    }
    await useNuxtApp().$store.dispatch('element/forceCreate', { page, element })

    wrapper = await mountSuspended(FileInputElement, {
      props: { element },
      global: {
        provide: {
          builder,
          currentPage: page,
          elementPage: page,
          mode,
          applicationContext: { builder, page, mode },
          element,
          workspace: {},
        },
      },
    })
    return wrapper
  }

  test.each([
    [['image/jpg'], 'image/jpeg'],
    [['image/jpeg'], 'image/jpeg'],
    [['IMAGE/JPG'], 'image/jpeg'],
    [['application/pdf'], 'application/pdf'],
    [['text/csv'], 'text/csv'],
    [['image/svg+xml'], 'image/svg+xml'],
    [
      [
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      ],
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    ],
    [['jpg'], '.jpg,.jpeg'],
    [['jpeg'], '.jpg,.jpeg'],
    [['.jpg'], '.jpg,.jpeg'],
    [['.jpeg'], '.jpg,.jpeg'],
    [['png'], '.png'],
    [['PNG'], '.png'],
    [['JPEG'], '.jpg,.jpeg'],
    [['.JPG'], '.jpg,.jpeg'],
    [['Image/PNG'], 'image/png'],
    [['image/*', 'audio/*', 'video/*'], 'image/*,audio/*,video/*'],
    [['text/*', 'application/*'], 'text/*,application/*'],
    [['', 'jpg', 'application/pdf', '.png'], '.jpg,.jpeg,application/pdf,.png'],
    [[], undefined],
    [[''], undefined],
  ])(
    'uses %j as the file picker filter %s',
    async (allowedFiletypes, expectedAccept) => {
      const wrapper = await mountFileInput(allowedFiletypes)

      expect(wrapper.get('input[type="file"]').attributes('accept')).toBe(
        expectedAccept
      )
    }
  )

  test('renders a markdown label and help text', async () => {
    const wrapper = await mountFileInput([], {
      label: { formula: "'Your **files**'", format: 'markdown' },
      help_text: {
        formula: "'Drop files [here](https://baserow.io)\n\nor click'",
        format: 'markdown',
      },
    })

    expect(wrapper.find('.ab-form-group__label strong').text()).toBe('files')
    const helpText = wrapper.find('.ab-file-input__help-text')
    expect(helpText.findAll('p.ab-text')).toHaveLength(2)
    expect(helpText.find('a.ab-link').attributes('href')).toBe(
      'https://baserow.io'
    )
  })

  test('keeps its files when an earlier input changes that its default does not read', async () => {
    const store = useNuxtApp().$store
    const wrapper = await mountFileInput([], {
      multiple: true,
      default_url: { formula: "get('form_data.1')" },
    })
    const page = wrapper.vm.elementPage
    // Two text inputs placed before the file input.
    page.graph = {
      0: 1,
      1: { next: { '': [2] } },
      2: { next: { '': [42] } },
      42: {},
    }
    for (const id of [1, 2]) {
      await store.dispatch('element/forceCreate', {
        page,
        element: { id, type: 'input_text', page_id: page.id },
      })
    }
    const setTextInput = (id, value) =>
      store.dispatch('formData/setFormData', {
        page,
        uniqueElementId: `${id}`,
        payload: { value, elementId: id, type: 'string', isValid: true },
      })
    const files = () =>
      store.getters['formData/getElementFormEntry'](page, '42').value
    const file = { __file__: true, name: 'a.txt', url: 'blob:a', size: 1 }

    await setTextInput(1, '')
    await nextTick()
    wrapper.vm.computedInputValue = [file]
    await nextTick()
    expect(files()).toEqual([file])

    await setTextInput(2, 'hello')
    await nextTick()
    expect(files()).toEqual([file])
  })

  test('follows its default until the visitor changes its files', async () => {
    const store = useNuxtApp().$store
    const wrapper = await mountFileInput([], {
      default_url: { formula: "get('form_data.1')" },
    })
    const page = wrapper.vm.elementPage
    // A text input placed before the file input.
    page.graph = { 0: 1, 1: { next: { '': [42] } }, 42: {} }
    await store.dispatch('element/forceCreate', {
      page,
      element: { id: 1, type: 'input_text', page_id: page.id },
    })
    const setTextInput = (value) =>
      store.dispatch('formData/setFormData', {
        page,
        uniqueElementId: '1',
        payload: { value, elementId: 1, type: 'string', isValid: true },
      })
    const value = () =>
      store.getters['formData/getElementFormEntry'](page, '42').value
    const file = { __file__: true, name: 'a.txt', url: 'blob:a', size: 1 }

    await setTextInput('https://example.com/a.png')
    await nextTick()
    expect(value()).toMatchObject({ url: 'https://example.com/a.png' })

    wrapper.vm.computedInputValue = file
    await nextTick()
    expect(value()).toEqual(file)

    await setTextInput('https://example.com/b.png')
    await nextTick()
    expect(value()).toEqual(file)
  })

  test('renders a plain help text without interpreting markdown', async () => {
    const wrapper = await mountFileInput([], {
      help_text: { formula: "'Drop **files** here'" },
    })

    const helpText = wrapper.find('.ab-file-input__help-text')
    expect(helpText.text()).toBe('Drop **files** here')
    expect(helpText.find('strong').exists()).toBe(false)
  })
})
