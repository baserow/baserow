import { TestApp } from '@baserow/test/helpers/testApp'
import GoogleDriveServiceForm from '@baserow/modules/integrations/google/components/GoogleDriveServiceForm'

describe('Google Drive services', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each(['new_file', 'updated_file'])(
    'configures %s using fixed filters',
    async (operation) => {
      const type = 'google_drive_' + operation
      const node = testApp.getRegistry().get('node', type)
      const serviceType = node.serviceType
      expect(serviceType.isTrigger).toBe(true)
      expect(serviceType.canBeImmediatelyDispatched()).toBe(true)
      const service = {
        type,
        folder_id: 'folder',
        drive_id: 'shared',
        mime_type: 'text/plain',
        integration_id: 12,
      }
      const wrapper = await testApp.mount(GoogleDriveServiceForm, {
        props: { service, serviceType, defaultValues: service },
      })
      expect(wrapper.html()).toMatchSnapshot()
      expect(wrapper.vm.getFormValues()).toEqual({
        folder_id: 'folder',
        drive_id: 'shared',
        mime_type: 'text/plain',
        integration_id: 12,
      })
    }
  )

  test.each([
    'list_files',
    'get_file',
    'download_file',
    'export_file',
    'upload_file',
    'copy_file',
    'create_folder',
  ])('exposes %s across products', (operation) => {
    const registry = testApp.getRegistry()
    const type = 'google_drive_' + operation
    const kind = registry.get('service', type)
    const button = registry.get('databaseWorkflowActionType', type)
    expect(button.serviceType).toBe(kind)
    expect(registry.get('workflowAction', type).serviceType).toBe(kind)
    expect(registry.get('node', type).serviceType).toBe(kind)
    expect(button.baselineDataSchema.type).toBe(
      operation === 'list_files' ? 'array' : 'object'
    )
    expect(kind.name).toBe('googleDrive.' + operation)
    expect(kind.getErrorMessage({ service: {} })).toBe(
      'googleDrive.integrationRequired'
    )
    expect(kind.missingScope({ connected: true, scopes: [] }, {})).toBe(true)
    expect(!!kind.isDataSource).toBe(
      ['list_files', 'get_file', 'download_file', 'export_file'].includes(
        operation
      )
    )
  })
})
