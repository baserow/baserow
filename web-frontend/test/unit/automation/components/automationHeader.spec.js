import { nextTick, ref } from 'vue'
import { TestApp } from '@baserow/test/helpers/testApp'
import AutomationHeader from '@baserow/modules/automation/components/AutomationHeader'

describe('AutomationHeader', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('the workflow switch keeps its name as its state changes', async () => {
    const workspace = ref({ id: 1 })
    const workflow = ref({ id: 2, state: 'draft', nodes: [] })
    const wrapper = await testApp.mount(AutomationHeader, {
      props: { automation: { id: 3, workspace: workspace.value } },
      global: {
        provide: { workflow, workspace, isDev: false },
        stubs: { WorkflowSettingsModal: true },
      },
    })
    const toggle = wrapper.get('[role="switch"]')
    expect(toggle.attributes('aria-label')).toBe(
      'automationHeader.workflowActive'
    )
    expect(toggle.attributes('aria-disabled')).toBe('true')

    workflow.value = {
      ...workflow.value,
      state: 'live',
      published_on: '2026-01-01T00:00:00Z',
    }
    await nextTick()
    expect(toggle.attributes('aria-label')).toBe(
      'automationHeader.workflowActive'
    )
    expect(toggle.attributes('aria-disabled')).toBeUndefined()
    expect(toggle.attributes('aria-checked')).toBe('true')
  })
})
