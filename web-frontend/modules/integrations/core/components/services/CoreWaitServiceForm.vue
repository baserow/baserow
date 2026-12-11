<template>
  <form @submit.prevent @keydown.enter.prevent>
    <FormGroup
      class="margin-bottom-2"
      small-label
      :label="$t('coreWaitServiceForm.modeLabel')"
      required
    >
      <RadioGroup
        :model-value="values.mode"
        :options="modeOptions"
        type="button"
        @update:model-value="chooseMode"
      />
    </FormGroup>
    <FormGroup
      v-if="values.mode === 'duration'"
      small-label
      :label="$t('coreWaitServiceForm.secondsLabel')"
      required
    >
      <p class="margin-top-0 margin-bottom-1">
        {{ secondsDescription }}
      </p>
      <InjectedFormulaInput
        v-model="values.seconds"
        :placeholder="$t('coreWaitServiceForm.secondsPlaceholder')"
      />
    </FormGroup>
    <template v-else>
      <FormGroup
        class="margin-bottom-2"
        small-label
        :label="$t('coreWaitServiceForm.untilLabel')"
        :helper-text="
          $t('coreWaitServiceForm.untilFailureHint', { duration: maxDuration })
        "
        required
      >
        <p class="margin-top-0 margin-bottom-1">
          {{
            $t('coreWaitServiceForm.untilDescription', {
              duration: maxDuration,
            })
          }}
        </p>
        <InjectedFormulaInput
          v-model="values.until"
          :placeholder="$t('coreWaitServiceForm.untilPlaceholder')"
        />
      </FormGroup>
      <FormGroup
        small-label
        :label="$t('coreWaitServiceForm.timezoneLabel')"
        :helper-text="$t('coreWaitServiceForm.timezoneHelper')"
        required
      >
        <TimezoneDropdown v-model="values.timezone" />
      </FormGroup>
    </template>
  </form>
</template>

<script>
import form from '@baserow/modules/core/mixins/form'
import moment from '@baserow/modules/core/moment'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import RadioGroup from '@baserow/modules/core/components/RadioGroup'
import TimezoneDropdown from '@baserow/modules/core/components/TimezoneDropdown'

// The units the maximum wait may be stated in, largest first.
const DURATION_UNITS = [
  { seconds: 24 * 60 * 60, key: 'coreWaitServiceForm.maxDays' },
  { seconds: 60 * 60, key: 'coreWaitServiceForm.maxHours' },
  { seconds: 60, key: 'coreWaitServiceForm.maxMinutes' },
]

export default {
  name: 'CoreWaitServiceForm',
  components: { InjectedFormulaInput, RadioGroup, TimezoneDropdown },
  mixins: [form],
  data() {
    return {
      allowedValues: ['seconds', 'mode', 'until', 'timezone'],
      values: {
        seconds: {},
        mode: 'duration',
        until: {},
        timezone: 'UTC',
      },
      zoneGuessed: false,
    }
  },
  computed: {
    modeOptions() {
      return [
        {
          label: this.$t('coreWaitServiceForm.modeDuration'),
          value: 'duration',
        },
        { label: this.$t('coreWaitServiceForm.modeUntil'), value: 'until' },
      ]
    },
    /**
     * The longest wait a single node may be configured for. Enforced by the
     * backend from the same setting; shown here so the designer knows the
     * bound before the node fails on it.
     */
    maxSeconds() {
      return this.$config.public.automationWaitMaxSeconds
    },
    /**
     * The maximum wait in the largest unit that divides it exactly, such as
     * "14 days" rather than 1209600 seconds.
     */
    maxDuration() {
      const seconds = Number(this.maxSeconds)
      const unit = this.maxDurationUnit
      if (unit) {
        return this.$t(unit.key, { count: seconds / unit.seconds })
      }
      return this.$t('coreWaitServiceForm.maxSeconds', { count: seconds })
    },
    /**
     * The unit `maxDuration` is stated in, or undefined when the maximum is not
     * a whole number of minutes and is stated in seconds.
     */
    maxDurationUnit() {
      const seconds = Number(this.maxSeconds)
      return DURATION_UNITS.find(
        (unit) => seconds >= unit.seconds && seconds % unit.seconds === 0
      )
    },
    /**
     * The maximum is given in seconds, as the input is, and in a larger unit
     * next to it. Without a larger unit it is stated once.
     */
    secondsDescription() {
      if (!this.maxDurationUnit) {
        return this.$t('coreWaitServiceForm.secondsDescriptionInSeconds', {
          duration: this.maxDuration,
        })
      }
      return this.$t('coreWaitServiceForm.secondsDescription', {
        max: this.maxSeconds,
        duration: this.maxDuration,
      })
    },
  },
  methods: {
    /**
     * Switches the mode. The first time a node is switched to "until", while it
     * has no date formula yet and its zone is still the default UTC, its zone
     * becomes the browser's, as for a new periodic trigger. The zone is not
     * guessed again until the form is reset, so switching back and forth keeps
     * a zone the designer chose, UTC included. A node with a date formula keeps
     * its saved zone.
     */
    chooseMode(mode) {
      if (
        mode === 'until' &&
        !this.zoneGuessed &&
        !this.values.until?.formula &&
        this.values.timezone === 'UTC'
      ) {
        this.values.timezone = moment.tz.guess()
        this.zoneGuessed = true
      }
      this.values.mode = mode
    },
    /**
     * Resetting the form brings back the node as it is saved, after an undo or
     * another user's change. A guess made before that is gone with the values
     * it was made for, so the zone may be guessed again for that node.
     */
    async reset(deep = false) {
      this.zoneGuessed = false
      await form.methods.reset.call(this, deep)
    },
  },
}
</script>
