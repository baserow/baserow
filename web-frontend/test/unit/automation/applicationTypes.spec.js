import { afterEach, beforeEach, describe, expect, test } from 'vitest'
import { TestApp } from '@baserow/test/helpers/testApp'

describe('AutomationApplicationType', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('template page is the first workflow', () => {
    const type = testApp.store.$registry.get('application', 'automation')
    const first = { id: 7, order: 1 }
    const automation = { id: 1, workflows: [{ id: 8, order: 2 }, first] }

    expect(type.getTemplatePage(automation)).toEqual({
      automation,
      workflow: first,
    })
    expect(type.getTemplatePage({ id: 2, workflows: [] })).toBeNull()
  })
})
