import { afterEach, beforeAll, describe, expect, test } from 'vitest'
import { TestApp } from '@baserow/test/helpers/testApp'

import {
  getDefaultPathLabel,
  getFormulaLabel,
} from '@baserow/modules/integrations/core/formulaText'

const formula = {
  formula: "concat('Hi ', get('page_parameter.id'))",
  mode: 'simple',
}

describe('formulaText', () => {
  let testApp = null

  beforeAll(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('names a path by its last two steps when nothing names it', () => {
    expect(getDefaultPathLabel('data_source.1.name')).toBe('1 › name')
  })

  test('labels a formula with the names its application gives its data', () => {
    const app = testApp.getApp()
    expect(getFormulaLabel(app, formula, (path) => `<${path}>`)).toBe(
      'Hi <page_parameter.id>'
    )
    expect(getFormulaLabel(app, formula)).toBe('Hi page_parameter › id')
    expect(getFormulaLabel(app, { formula: '', mode: 'simple' })).toBe('')
  })
})
