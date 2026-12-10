import { describe, expect, test } from 'vitest'

import {
  DateFilterWidgetType,
  TextFilterWidgetType,
  SummaryWidgetType,
} from '@baserow/modules/dashboard/widgetTypes'

const app = {
  $i18n: {
    t: (key) => key,
  },
}

describe('SummaryWidgetType', () => {
  const widget = { data_source_id: 42 }
  const widgetType = new SummaryWidgetType({ app })

  test('owns data-source loading and configuration state', () => {
    expect(widgetType.isLoading(widget, {})).toBe(true)
    expect(widgetType.isLoading(widget, { 42: { result: 1 } })).toBe(false)
    expect(widgetType.isMisconfigured(widget, { 42: { _error: true } })).toBe(
      true
    )
  })

  test.each([{ result: null }, { result: 0 }, { results: [] }, {}])(
    'distinguishes successfully loaded %j from initial loading',
    (result) => {
      expect(widgetType.hasLoadedData(widget, {})).toBe(false)
      expect(widgetType.isLoading(widget, { 42: { _loading: true } })).toBe(
        true
      )
      const refreshing = { ...result, _loaded: true, _loading: true }
      expect(widgetType.hasLoadedData(widget, { 42: refreshing })).toBe(true)
      expect(widgetType.isLoading(widget, { 42: refreshing })).toBe(true)
      expect(
        widgetType.isLoading(widget, { 42: { ...result, _loaded: true } })
      ).toBe(false)
    }
  )

  test('owns its header presentation', () => {
    expect(widgetType.showHeaderBorder).toBe(false)
  })
})

test('filter refresh targets include only enabled links and support the public link graph', () => {
  const type = new TextFilterWidgetType({ app })
  expect(
    type.getTargetWidgetIds({
      target_filters: [
        { target_widget_id: 1 },
        { target_widget_id: 2, enabled: true },
        { target_widget_id: 3, enabled: false },
      ],
    })
  ).toEqual([1, 2])
  expect(type.getTargetWidgetIds({ target_widget_ids: [1, 2] })).toEqual([1, 2])
})

test('filters and summaries can both be added', () => {
  const filter = new TextFilterWidgetType({ app })
  const summary = new SummaryWidgetType({ app })
  expect(filter.variations.map(({ type }) => type.getType())).toEqual([
    'text_filter',
    'text_filter',
  ])
  expect(summary.variations.map(({ type }) => type.getType())).toEqual([
    'summary',
  ])
  expect(filter.component).toBeDefined()
})

test('widgets describe themselves in the add widget modal', () => {
  const variations = [
    ...new SummaryWidgetType({ app }).variations,
    ...new TextFilterWidgetType({ app }).variations,
  ]
  expect(variations.map(({ description }) => description)).toEqual([
    'summaryWidget.description',
    'textFilterWidget.description',
    'textFilterWidget.choiceSelectorDescription',
  ])
})

test('choice selector creates a dropdown filter with raw field selection', () => {
  const type = new TextFilterWidgetType({ app })
  expect(
    type.variations.find(
      ({ name }) => name === 'textFilterWidget.choiceSelector'
    ).params
  ).toEqual({
    mode: 'dropdown',
    multiple: false,
    options: { mode: 'raw', formula: '' },
  })
})

test('a linked widget shows both range endpoints in the configured format', () => {
  const type = new DateFilterWidgetType({ app })
  expect(
    type.getDisplayValue(
      { mode: 'range', date_format: 'EU' },
      {
        start: '2026-11-29',
        end: '2026-12-01',
      }
    )
  ).toBe('29/11/2026 – 01/12/2026')
  expect(type.getDisplayValue({ mode: 'range' }, '')).toBe('')
})
