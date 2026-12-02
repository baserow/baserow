import isEqual from 'lodash/isEqual'
import { getFormulaReferences } from '@baserow/modules/core/formula/references'
import {
  convertDateFilterValue,
  formatDateFilterValue,
  refreshWidgetSources,
  getTextFilterDefaultValue,
  isTextFilterNumberInput,
} from '@baserow/modules/dashboard/utils/widgetFilters'
import DateFilterWidgetSvg from '@baserow/modules/dashboard/assets/images/widgets/date_filter_widget.svg?url'
import DateFilterWidget from '@baserow/modules/dashboard/components/widget/DateFilterWidget'
import DateFilterWidgetSettings from '@baserow/modules/dashboard/components/widget/DateFilterWidgetSettings'
import TextFilterWidgetSvg from '@baserow/modules/dashboard/assets/images/widgets/text_filter_widget.svg?url'
import TextFilterWidget from '@baserow/modules/dashboard/components/widget/TextFilterWidget'
import TextFilterWidgetSettings from '@baserow/modules/dashboard/components/widget/TextFilterWidgetSettings'
import { Registerable } from '@baserow/modules/core/registry'
import SummaryWidgetSvg from '@baserow/modules/dashboard/assets/images/widgets/summary_widget.svg?url'
import SummaryWidget from '@baserow/modules/dashboard/components/widget/SummaryWidget'
import SummaryWidgetSettings from '@baserow/modules/dashboard/components/widget/SummaryWidgetSettings'

export class WidgetType extends Registerable {
  constructor(...args) {
    super(...args)
    this.type = this.getType()

    if (this.type === null) {
      throw new Error('The type name of a widget type must be set.')
    }

    if (this.name === null) {
      throw new Error('The name of a widget type must be set.')
    }
  }

  /**
   * Preview size in grid units. Keep it aligned with `grid_layout.default_width`
   * and `default_height` in `baserow.contrib.dashboard.widgets.registries` and
   * `baserow.contrib.dashboard.widgets.widget_types`.
   */
  get initialGridSize() {
    return { width: 3, height: 9 }
  }

  get name() {
    return null
  }

  /** A short explanation shown when hovering the widget in the add widget modal. */
  get description() {
    return null
  }

  get createWidgetImage() {
    return null
  }

  get component() {
    return null
  }

  get settingsComponent() {
    return null
  }

  /**
   * When the same widget can be created with different
   * options resulting in different name, image, and
   * settings.
   */
  get variations() {
    return [
      {
        name: this.name,
        description: this.description,
        createWidgetImage: this.createWidgetImage,
        type: this,
        params: {},
        dropdownIcon: '',
      },
    ]
  }

  getOrder() {
    return 0
  }

  isLoading(widget, data) {
    return false
  }

  hasLoadedData(widget, data) {
    return false
  }

  isMisconfigured(widget, data) {
    return false
  }

  get showHeaderBorder() {
    return true
  }

  get hasCard() {
    return true
  }

  isAvailable() {
    return true
  }

  getDeactivatedModal() {
    return null
  }

  get isDisplayWidget() {
    return false
  }

  get isFilterWidget() {
    return false
  }

  /**
   * Whether the widget shows controls that viewers use, like a filter's input.
   * While the dashboard is edited, they can't be used or focused: a click
   * selects the widget like any other. See `DashboardWidget`.
   */
  get hasControls() {
    return false
  }

  /** Widget lifecycle hooks receive the local Vuex context and widget registry. */
  afterCreate(widget, context) {}

  afterUpdate(widget, context, previousWidget) {}

  afterDelete(widget, context) {}

  /** Called after the server accepts a configuration update. */
  afterSave(widget, context, values) {}

  valueChanged(widget, context, value) {}

  getTargetWidgetIds(widget) {
    return []
  }
}

export class DataSourceWidgetType extends WidgetType {
  get isDisplayWidget() {
    return true
  }

  getDataSourceId(widget) {
    return widget.data_source_id
  }

  afterCreate(widget, context) {
    if (
      context.state.dataSources.some(
        (source) => source.id === widget.data_source_id
      )
    ) {
      context.dispatch('refreshDataSources', [widget.data_source_id])
    }
  }

  /** Refresh dependencies when a display widget changes its source. */
  afterUpdate(widget, context, previousWidget) {
    if (widget.data_source_id !== previousWidget.data_source_id) {
      context.dispatch(
        'refreshDataSources',
        [previousWidget.data_source_id, widget.data_source_id].filter(Boolean)
      )
    }
  }

  getDataSourceData(widget, data) {
    return data?.[widget.data_source_id]
  }

  isLoading(widget, data, withoutLiveData = false) {
    if (withoutLiveData) {
      return false
    }
    const dataSourceData = this.getDataSourceData(widget, data)
    return (
      !dataSourceData ||
      dataSourceData._loading === true ||
      Object.keys(dataSourceData).length === 0
    )
  }

  hasLoadedData(widget, data) {
    const source = this.getDataSourceData(widget, data)
    return source?._loaded === true
  }

  isMisconfigured(widget, data) {
    return Boolean(this.getDataSourceData(widget, data)?._error)
  }
}

export class SummaryWidgetType extends DataSourceWidgetType {
  static getType() {
    return 'summary'
  }

  get initialGridSize() {
    return { width: 2, height: 4 }
  }

  get name() {
    const { $i18n: i18n } = this.app
    return i18n.t('summaryWidget.name')
  }

  get description() {
    return this.app.$i18n.t('summaryWidget.description')
  }

  get createWidgetImage() {
    return SummaryWidgetSvg
  }

  get component() {
    return SummaryWidget
  }

  get settingsComponent() {
    return SummaryWidgetSettings
  }

  get showHeaderBorder() {
    return false
  }
}

export class FilterWidgetType extends WidgetType {
  get initialGridSize() {
    return { width: 2, height: 2 }
  }

  get hasCard() {
    return false
  }

  get isFilterWidget() {
    return true
  }

  get hasControls() {
    return true
  }

  getDefaultValue(widget) {
    return null
  }

  getDisplayValue(widget, value) {
    return value
  }

  /** How the target editor seeds a new condition for this widget. */
  getTargetConditionOptions() {
    return { useWidgetValue: true }
  }

  /** Tell the editor when a saved condition refers to an unavailable value. */
  getTargetConditionWarning(widget, value) {
    return null
  }

  getValueSchema(widget) {
    throw new Error('Filter types must define their value schema.')
  }

  /** Accepted input format, which can be stricter than the formula schema. */
  getDispatchValueFormat(widget) {
    return this.getValueSchema(widget).type
  }

  afterCreate(widget, context) {
    if (!Object.hasOwn(context.state.widgetValues, widget.id)) {
      this.valueChanged(widget, context, this.getDefaultValue(widget))
    }
  }

  getValueAfterUpdate(widget, previousWidget, value) {
    return isEqual(
      this.getDefaultValue(widget),
      this.getDefaultValue(previousWidget)
    )
      ? value
      : this.getDefaultValue(widget)
  }

  /** Restore a viewer selection in the mode that survived a failed settings save. */
  normalizeSelection(widget, value) {
    return this.getDefaultValue({ ...widget, default_value: value })
  }

  /** Reconcile viewer values; editing links refreshes both old and new targets. */
  afterUpdate(widget, context, previousWidget) {
    this.valueChanged(
      widget,
      context,
      this.getValueAfterUpdate(
        widget,
        previousWidget,
        context.state.widgetValues[widget.id],
        context.state.widgetSelections?.[widget.id]
      )
    )
    if (
      !isEqual(widget.target_filters, previousWidget.target_filters) ||
      !isEqual(widget.target_widget_ids, previousWidget.target_widget_ids)
    ) {
      refreshWidgetSources(previousWidget, context)
      refreshWidgetSources(widget, context)
    }
  }

  afterDelete(widget, context) {
    refreshWidgetSources(widget, context)
    context.commit('DELETE_WIDGET_VALUE', widget.id)
  }

  /** Refresh persisted groups after the server accepts the configuration. */
  afterSave(widget, context, values) {
    if (Object.hasOwn(values, 'target_filters'))
      refreshWidgetSources(widget, context)
  }

  valueChanged(widget, context, value) {
    if (isEqual(context.state.widgetValues[widget.id], value)) return
    context.commit('SET_WIDGET_VALUE', { widgetId: widget.id, value })
    refreshWidgetSources(widget, context)
  }

  getTargetWidgetIds(widget) {
    return widget.target_filters
      ? widget.target_filters
          .filter((link) => link.enabled !== false)
          .map((link) => link.target_widget_id)
      : widget.target_widget_ids || []
  }
}

export class TextFilterWidgetType extends FilterWidgetType {
  get variations() {
    const variations = super.variations
    if (!variations.length) return variations
    return [
      ...variations,
      {
        ...variations[0],
        name: this.app.$i18n.t('textFilterWidget.choiceSelector'),
        description: this.app.$i18n.t(
          'textFilterWidget.choiceSelectorDescription'
        ),
        params: {
          mode: 'dropdown',
          multiple: false,
          options: { mode: 'raw', formula: '' },
        },
      },
    ]
  }

  isMultiple(widget) {
    return widget.mode === 'dropdown' && widget.multiple === true
  }

  getValueAfterUpdate(widget, previousWidget, value) {
    // A configured default only fills an empty filter, never an active selection.
    if (value?.length) {
      const selection = this.getDefaultValue({
        ...widget,
        default_value: value,
      })
      return isTextFilterNumberInput(widget) && selection === ''
        ? this.getDefaultValue(widget)
        : selection
    }
    // Normalizing the default for a new mode must not replace the viewer's selection.
    if (
      this.isMultiple(widget) !== this.isMultiple(previousWidget) &&
      isEqual(
        this.getDefaultValue(widget),
        this.getDefaultValue({
          ...widget,
          default_value: previousWidget.default_value,
        })
      )
    ) {
      return this.getDefaultValue({ ...widget, default_value: value })
    }
    return super.getValueAfterUpdate(widget, previousWidget, value)
  }

  afterOptionsLoad(widget, context, options) {
    if (widget.mode !== 'dropdown') return
    const available = new Set(options)
    const retainAvailable = (value) =>
      Array.isArray(value)
        ? value.filter((item) => available.has(item))
        : available.has(value)
          ? value
          : ''
    const previousDefault = this.getDefaultValue(widget)
    const defaultValue = retainAvailable(previousDefault)
    const selectedValue = retainAvailable(context.state.widgetValues[widget.id])
    if (!isEqual(previousDefault, defaultValue)) {
      // Only use the still valid defaults locally: merely viewing a dashboard
      // must not change its settings or add an entry to the viewer's undo
      // history. The stored default changes when an editor changes it.
      context.commit('UPDATE_WIDGET', {
        widgetId: widget.id,
        values: { default_value: defaultValue },
      })
    }
    this.valueChanged(widget, context, selectedValue)
  }

  getDefaultValue(widget) {
    return getTextFilterDefaultValue(widget)
  }

  getValueSchema(widget) {
    return this.isMultiple(widget)
      ? { type: 'array', items: { type: 'string' }, title: widget.title }
      : { type: 'string', title: widget.title }
  }

  getDispatchValueFormat(widget) {
    return isTextFilterNumberInput(widget)
      ? 'number'
      : super.getDispatchValueFormat(widget)
  }

  static getType() {
    return 'text_filter'
  }

  get name() {
    return this.app.$i18n.t('textFilterWidget.name')
  }

  get description() {
    return this.app.$i18n.t('textFilterWidget.description')
  }

  get createWidgetImage() {
    return TextFilterWidgetSvg
  }

  get component() {
    return TextFilterWidget
  }

  get settingsComponent() {
    return TextFilterWidgetSettings
  }
}

export class DateFilterWidgetType extends FilterWidgetType {
  static getType() {
    return 'date_filter'
  }

  get name() {
    return this.app.$i18n.t('dateFilterWidget.name')
  }

  get description() {
    return this.app.$i18n.t('dateFilterWidget.description')
  }

  get createWidgetImage() {
    return DateFilterWidgetSvg
  }

  get component() {
    return DateFilterWidget
  }

  get settingsComponent() {
    return DateFilterWidgetSettings
  }

  getDefaultValue(widget) {
    if (widget.mode === 'range') {
      return widget.default_value && widget.default_end_date
        ? { start: widget.default_value, end: widget.default_end_date }
        : ''
    }
    return widget.default_value || ''
  }

  getTargetConditionOptions(whenEmpty, widget) {
    if (whenEmpty) return { useWidgetValue: false }
    const operators = [
      'date_is',
      'date_is_not',
      'date_is_before',
      'date_is_on_or_before',
      'date_is_after',
      'date_is_on_or_after',
    ]
    return {
      useWidgetValue: true,
      filterTypes: Object.fromEntries(
        operators.map((type) => [
          type,
          this.app.$registry.get('viewFilter', type),
        ])
      ),
      initialConditions:
        widget.mode === 'range'
          ? [
              { type: 'date_is_on_or_after', property: 'start' },
              { type: 'date_is_on_or_before', property: 'end' },
            ]
          : null,
      chooseFieldLabel: this.app.$i18n.t('dateFilterWidget.chooseDateField'),
      noFieldsLabel: this.app.$i18n.t('dateFilterWidget.noDateFields'),
    }
  }

  getTargetConditionWarning(widget, value) {
    const widgetPath = `widget_data.${widget.id}`
    const references = getFormulaReferences(value)
    if (widget.mode === 'range') {
      // The whole range is still valid inside formulas that extract one day.
      return references.some(
        ({ path, usage }) => path === widgetPath && usage === 'result'
      )
        ? this.app.$i18n.t('dateRangeConditions.chooseBound')
        : null
    }
    return references.some(
      ({ path, usage }) =>
        path === `${widgetPath}.start` ||
        path === `${widgetPath}.end` ||
        (path === widgetPath && usage === 'object')
    )
      ? this.app.$i18n.t('dateRangeConditions.chooseDate')
      : null
  }

  getDisplayValue(widget, value) {
    return formatDateFilterValue(value, widget.date_format)
  }

  getValueSchema(widget) {
    const date = { type: 'string', format: 'date' }
    if (widget.mode === 'range') {
      return {
        type: 'object',
        title: widget.title,
        properties: {
          start: {
            ...date,
            title: this.app.$i18n.t('dateFilterWidget.startDate'),
          },
          end: { ...date, title: this.app.$i18n.t('dateFilterWidget.endDate') },
        },
      }
    }
    return { ...date, title: widget.title }
  }

  normalizeSelection(widget, value) {
    return convertDateFilterValue(value, widget.mode)
  }

  getValueAfterUpdate(widget, previousWidget, value, selection) {
    // Clearing the date is an explicit selection until the dashboard is reopened.
    if (selection) return this.normalizeSelection(widget, value)
    if (widget.mode !== previousWidget.mode) return this.getDefaultValue(widget)
    return super.getValueAfterUpdate(widget, previousWidget, value)
  }
}
