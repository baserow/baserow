import { computed } from 'vue'
import { useStore } from 'vuex'

export function useFilterWidgetValue(props) {
  const store = useStore()
  const { $registry } = useNuxtApp()
  return computed({
    get() {
      const values =
        store.getters[
          `${props.storePrefix}dashboardApplication/getWidgetValues`
        ]
      return (
        values[props.widget.id] ??
        $registry
          .get('dashboardWidget', props.widget.type)
          .getDefaultValue(props.widget)
      )
    },
    set(value) {
      store.dispatch(
        `${props.storePrefix}dashboardApplication/setWidgetValue`,
        {
          widgetId: props.widget.id,
          value,
        }
      )
    },
  })
}
