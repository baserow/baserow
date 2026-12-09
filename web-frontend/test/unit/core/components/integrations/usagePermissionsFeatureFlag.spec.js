import { TestApp } from '@baserow/test/helpers/testApp'
import IntegrationEditForm from '@baserow/modules/core/components/integrations/IntegrationEditForm'
import { UsagePermissionsIdentitySettingsType } from '@baserow/modules/core/identitySettingsTypes'

describe('usage permissions instance rollout', () => {
  let testApp
  beforeEach(() => {
    testApp = new TestApp()
  })
  afterEach(async () => {
    await testApp.afterEach()
  })

  test.each([false, true])(
    'policy controls and submitted fields follow instance flag: %s',
    async (enabled) => {
      const policy = [{ subject_type: 'auth.User', subject_id: 1 }]
      const flag = (name, { instanceOnly } = {}) => enabled && instanceOnly
      const setting = new UsagePermissionsIdentitySettingsType({
        app: { $featureFlagIsEnabled: flag },
      })
      expect(setting.isActive()).toBe(enabled)
      expect(setting.getSubmitValues({ usage_permissions: policy })).toEqual(
        enabled ? { usage_permissions: policy } : {}
      )
      const wrapper = await testApp.mount(IntegrationEditForm, {
        props: {
          application: { id: 2, type: 'shared', workspace: { id: 1 } },
          integrationType: {
            formComponent: { template: '<div />' },
            getFormProps: () => ({}),
          },
          defaultValues: { name: 'Shared', usage_permissions: policy },
        },
        global: {
          mocks: { $featureFlagIsEnabled: flag, $hasPermission: () => true },
          stubs: {
            UsagePermissionsForm: {
              name: 'UsagePermissionsForm',
              template: '<div class="usage-policy-form" />',
            },
          },
        },
      })
      expect(wrapper.find('.usage-policy-form').exists()).toBe(enabled)
      await wrapper.get('form').trigger('submit')
      const submitted = wrapper.emitted('submitted')[0][0]
      expect('usage_permissions' in submitted).toBe(enabled)
    }
  )
})
