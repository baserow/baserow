<template>
  <div class="view-date-selector">
    <button
      type="button"
      class="view-date-selector__prev"
      :aria-label="labels.previous"
      @click="selectPrevious"
    >
      <i class="iconoir-nav-arrow-left"></i>
    </button>
    <button
      type="button"
      class="view-date-selector__next"
      :aria-label="labels.next"
      @click="selectNext"
    >
      <i class="iconoir-nav-arrow-right"></i>
    </button>

    <Button type="secondary" size="large" @click="selectToday">
      {{ $t('viewDateSelector.today') }}
    </Button>
  </div>
</template>

<script>
import moment from '@baserow/modules/core/moment'

export default {
  name: 'ViewDateSelector',
  emits: ['date-selected'],
  props: {
    selectedDate: {
      type: Object, // a moment object
      required: true,
    },
    unit: {
      type: String,
      default: 'day',
    },
  },
  computed: {
    labels() {
      return {
        day: {
          previous: this.$t('viewDateSelector.previousDay'),
          next: this.$t('viewDateSelector.nextDay'),
        },
        week: {
          previous: this.$t('viewDateSelector.previousWeek'),
          next: this.$t('viewDateSelector.nextWeek'),
        },
        month: {
          previous: this.$t('viewDateSelector.previousMonth'),
          next: this.$t('viewDateSelector.nextMonth'),
        },
        year: {
          previous: this.$t('viewDateSelector.previousYear'),
          next: this.$t('viewDateSelector.nextYear'),
        },
      }[this.unit]
    },
  },
  methods: {
    selectPrevious() {
      const newSelectedDate = moment(this.selectedDate).subtract(1, this.unit)
      this.$emit('date-selected', newSelectedDate.startOf(this.unit))
    },
    selectToday() {
      // use the same timezone as the selected date
      const now = moment().utcOffset(this.selectedDate.utcOffset())
      this.$emit('date-selected', now.startOf(this.unit))
    },
    selectNext() {
      const newSelectedDate = moment(this.selectedDate).add(1, this.unit)
      this.$emit('date-selected', newSelectedDate.startOf(this.unit))
    },
  },
}
</script>
