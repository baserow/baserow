import isEqual from 'lodash/isEqual'
import { notifyIf } from '@baserow/modules/core/utils/error'

/** Save only the changed settings, with their previous values for undo. */
export function useFilterWidgetSettings(props) {
  const { $store } = useNuxtApp()

  const updateSetting = (field, value) => updateSettings({ [field]: value })

  async function updateSettings(changes, options) {
    const values = Object.fromEntries(
      Object.entries(changes).filter(
        ([key, value]) => !isEqual(value, props.widget[key])
      )
    )
    if (!Object.keys(values).length) return true
    const originalValues = Object.fromEntries(
      Object.keys(values).map((key) => [key, props.widget[key]])
    )
    try {
      await $store.dispatch(
        `${props.storePrefix}dashboardApplication/updateWidget`,
        {
          ...options,
          widgetId: props.widget.id,
          values,
          originalValues,
        }
      )
      return true
    } catch (error) {
      notifyIf(error, 'dashboard')
      return false
    }
  }

  return { updateSetting, updateSettings }
}
