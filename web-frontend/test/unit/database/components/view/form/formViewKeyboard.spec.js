import { TestApp } from '@baserow/test/helpers/testApp'
import UploadFileDropzone from '@baserow/modules/core/components/files/UploadFileDropzone'
import RowEditFieldEmail from '@baserow/modules/database/components/row/RowEditFieldEmail'
import RowEditFieldFile from '@baserow/modules/database/components/row/RowEditFieldFile'
import RowEditFieldPhoneNumber from '@baserow/modules/database/components/row/RowEditFieldPhoneNumber'
import TableCSVImporter from '@baserow/modules/database/components/table/TableCSVImporter'
import TableExcelImporter from '@baserow/modules/database/components/table/TableExcelImporter'
import TableJSONImporter from '@baserow/modules/database/components/table/TableJSONImporter'
import TableXMLImporter from '@baserow/modules/database/components/table/TableXMLImporter'
import FormPageField from '@baserow/modules/database/components/view/form/FormPageField'
import FormViewFieldMultipleCollaboratorsCheckboxes from '@baserow/modules/database/components/view/form/FormViewFieldMultipleCollaboratorsCheckboxes'
import FormViewFieldMultipleSelectCheckboxes from '@baserow/modules/database/components/view/form/FormViewFieldMultipleSelectCheckboxes'
import FormViewFieldSingleSelectRadios from '@baserow/modules/database/components/view/form/FormViewFieldSingleSelectRadios'
import FormViewSubmitted from '@baserow/modules/database/components/view/form/FormViewSubmitted'

describe('Public form keyboard use', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const mountField = (component, field, value) =>
    testApp.mount(component, {
      props: {
        field: { id: 1, ...field },
        value,
        readOnly: false,
        workspaceId: 0,
      },
    })

  const expectButton = (wrapper) => {
    expect(wrapper.element.tagName).toBe('BUTTON')
    expect(wrapper.attributes('type')).toBe('button')
  }

  test.each([
    [UploadFileDropzone, '.upload-files__dropzone'],
    [TableCSVImporter, '.file-upload__button'],
    [TableExcelImporter, '.file-upload__button'],
    [TableJSONImporter, '.file-upload__button'],
    [TableXMLImporter, '.file-upload__button'],
  ])(
    '%#: the file control is a button that opens the chooser',
    async (component, selector) => {
      const wrapper = await testApp.mount(component)
      const chooser = vi.spyOn(
        wrapper.find('input[type="file"]').element,
        'click'
      )

      expectButton(wrapper.find(selector))
      await wrapper.find(selector).trigger('click')
      expect(chooser).toHaveBeenCalled()
    }
  )

  test('add a file is a button', async () => {
    const wrapper = await mountField(RowEditFieldFile, { type: 'file' }, [])
    expect(wrapper.find('.button-text').element.tagName).toBe('BUTTON')
  })

  const option = { id: 2, value: 'Small', color: 'blue', name: 'Ops' }

  test.each([
    [FormViewFieldSingleSelectRadios, 'single_select', option, null],
    [FormViewFieldMultipleSelectCheckboxes, 'multiple_select', [option], []],
    [
      FormViewFieldMultipleCollaboratorsCheckboxes,
      'multiple_collaborators',
      [option],
      [],
    ],
  ])(
    '%#: clear value is a button that clears the answer without sending the form',
    async (component, type, value, cleared) => {
      const form = document.body.appendChild(document.createElement('form'))
      const send = vi.fn((event) => event.preventDefault())
      form.addEventListener('submit', send)
      const wrapper = await testApp.mount(component, {
        props: {
          field: { id: 1, type, select_options: [option] },
          value,
          readOnly: false,
          workspaceId: 0,
        },
        attachTo: form,
      })
      const clear = wrapper.find('.form-view__clear-value')

      expect(clear.element.tagName).toBe('BUTTON')
      await clear.trigger('click')
      expect(wrapper.emitted('update')[0][0]).toEqual(cleared)
      expect(send).not.toHaveBeenCalled()
      form.remove()
    }
  )

  test('a yes/no question is a checkbox named by the question shown', async () => {
    const wrapper = await testApp.mount(FormPageField, {
      props: {
        slug: 'abc',
        value: true,
        field: {
          name: 'Do you agree to the terms?',
          field: { id: 1, name: 'agree_terms', type: 'boolean' },
          field_component: 'default',
          _: { touched: false },
        },
      },
    })
    const checkbox = wrapper.find('input[type="checkbox"]')

    expect(checkbox.attributes('aria-label')).toBe('Do you agree to the terms?')
    expect(checkbox.element.checked).toBe(true)
    await checkbox.setValue(false)
    expect(wrapper.emitted('input')[0]).toEqual([false])
  })

  test('email and phone inputs offer browser autofill', async () => {
    const email = await mountField(RowEditFieldEmail, { type: 'email' }, '')
    const phone = await mountField(
      RowEditFieldPhoneNumber,
      { type: 'phone_number' },
      ''
    )

    expect(email.find('input').attributes('type')).toBe('email')
    expect(email.find('input').attributes('autocomplete')).toBe('email')
    expect(phone.find('input').attributes('autocomplete')).toBe('tel')
  })

  test('the thank you message gets focus once the form is sent', async () => {
    const wrapper = await testApp.mount(FormViewSubmitted, {
      props: {
        isRedirect: false,
        submitActionRedirectUrl: '',
        submitActionMessage: 'Thanks!',
        showLogo: false,
      },
      global: { stubs: { FormViewFooterLinks: true } },
    })

    expect(document.activeElement).toBe(wrapper.find('h1').element)
    expect(wrapper.find('h1').attributes('tabindex')).toBe('-1')
  })
})
