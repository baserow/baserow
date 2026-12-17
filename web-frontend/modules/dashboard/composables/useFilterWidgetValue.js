import { computed, onBeforeUnmount } from 'vue'
import { useStore } from 'vuex'
import debounce from 'lodash/debounce'
import { captureEvent } from '@baserow/modules/core/utils/analytics'

// A text filter sets its value on every keystroke, so the event is sent once the
// viewer has stopped changing the filter for this long.
export const FILTER_APPLIED_DEBOUNCE_MS = 2000

export function useFilterWidgetValue(props) {
  const store = useStore()
  const { $registry, $posthog } = useNuxtApp()

  // PostHog attaches the current URL. Navigation can change it before unmount.
  const captureFilterApplied = debounce((url, widgetType) => {
    if (window.location.href === url) {
      captureEvent($posthog, 'dashboard_filter_applied', {
        widget_type: widgetType,
      })
    }
  }, FILTER_APPLIED_DEBOUNCE_MS)
  onBeforeUnmount(() => captureFilterApplied.cancel())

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
      // Sent from the dashboard in the app only: never from a public
      // dashboard, nor from the preview of a template.
      if (
        props.storePrefix === '' &&
        !store.getters['dashboardApplication/isPublic']
      ) {
        captureFilterApplied(window.location.href, props.widget.type)
      }
    },
  })
}
