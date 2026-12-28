<template>
  <PaginatedDropdown
    :value="modelValue"
    :fetch-page="fetchTimezonePage"
    :add-empty-item="false"
    :initial-display-name="modelValue"
    :fetch-on-open="true"
    :debounce-time="20"
    :page-size="pageSize"
    :fixed-items="true"
    @input="(timezone) => emit('update:modelValue', timezone)"
  ></PaginatedDropdown>
</template>

<script setup>
import moment from '@baserow/modules/core/moment'
import PaginatedDropdown from '@baserow/modules/core/components/PaginatedDropdown'

defineProps({
  /**
   * The IANA name of the selected time zone, for example `Europe/Amsterdam`.
   */
  modelValue: {
    type: String,
    default: null,
  },
})
const emit = defineEmits(['update:modelValue'])

const pageSize = 100

function filterTimezones(value) {
  return moment.tz.names().filter((timezone) => {
    return timezone.toLowerCase().includes(value.toLowerCase())
  })
}

function fetchTimezonePage(page, search) {
  const start = (page - 1) * pageSize
  const results = filterTimezones(search || '')
  // The paginated dropdown expects a HTTP response-like object.
  return {
    data: {
      count: results.length,
      next: results.length > start + pageSize ? page + 1 : null,
      previous: page > 1 ? page - 1 : null,
      results: results.slice(start, start + pageSize).map((timezone) => {
        return {
          id: timezone,
          value: timezone,
        }
      }),
    },
  }
}
</script>
