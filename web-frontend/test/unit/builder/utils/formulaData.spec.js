import { describe, expect, test } from 'vitest'

import { createFormulaData } from '@baserow/modules/builder/utils/formulaData'

// A provider of page parameters, naming each step of its paths in capitals.
const pageParameter = {
  type: 'page_parameter',
  getDataChunk: (applicationContext, [name]) =>
    applicationContext.pageParameters[name],
  getPathTitle: (applicationContext, parts) =>
    `${applicationContext.prefix}${parts.at(-1).toUpperCase()}`,
  getEditorValueSource: () => 'From the page address',
}

const app = {
  $registry: {
    exists: (registry, name) =>
      registry === 'builderDataProvider' && name === 'page_parameter',
    get: (registry, name) => {
      if (registry === 'builderDataProvider') {
        return { page_parameter: pageParameter }[name]
      }
      return null
    },
  },
}

describe('createFormulaData', () => {
  const context = { prefix: '#', pageParameters: { id: '42' } }
  // `user` isn't registered here: it's left out.
  const formulaData = createFormulaData(
    app,
    ['page_parameter', 'user'],
    () => context
  )

  test('names a path by its provider, or by its own parts', () => {
    expect(formulaData.getPathLabel('page_parameter.id')).toBe(
      '#PAGE_PARAMETER › #ID'
    )
    expect(formulaData.getPathLabel('data_source.1.name')).toBe('1 › name')
  })

  test('says where the value of a path comes from', () => {
    expect(formulaData.getValueSource('page_parameter.id')).toBe(
      'From the page address'
    )
    expect(formulaData.getValueSource('user.email')).toBe('')
  })

  test('reads the current context each time', () => {
    context.prefix = '!'
    expect(formulaData.getPathLabel('page_parameter.id')).toBe(
      '!PAGE_PARAMETER › !ID'
    )
    context.prefix = '#'
  })

  test('gives the data of its providers to the formulas', () => {
    expect(formulaData.getFormulaContext().get('page_parameter.id')).toBe('42')
  })
})
