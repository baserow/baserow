<template>
  <form @submit.prevent @keydown.enter.prevent>
    <CustomStyleButton
      v-model="values.styles"
      style-key="input"
      :config-block-types="['input']"
      :theme="builder.theme"
    />
    <FormGroup
      small-label
      :label="$t('generalForm.labelTitle')"
      class="margin-bottom-2"
      required
    >
      <InjectedFormulaInput
        v-model="values.label"
        :placeholder="$t('generalForm.labelPlaceholder')"
        :allowed-formats="allowedFormats"
      />
    </FormGroup>
    <FormGroup
      small-label
      :label="$t('generalForm.defaultValueTitle')"
      class="margin-bottom-2"
      required
    >
      <InjectedFormulaInput
        v-model="values.default_value"
        :placeholder="$t('generalForm.defaultValuePlaceholder')"
      />
    </FormGroup>
    <FormGroup
      small-label
      :label="$t('generalForm.placeholderTitle')"
      class="margin-bottom-2"
      required
    >
      <InjectedFormulaInput
        v-model="values.placeholder"
        :placeholder="placeholderHint"
      />
    </FormGroup>
    <FormGroup
      small-label
      :label="$t('generalForm.requiredTitle')"
      class="margin-bottom-2"
      required
    >
      <Checkbox v-model="values.required"></Checkbox>
    </FormGroup>
    <FormGroup
      small-label
      :label="$t('durationInputElementForm.durationFormatTitle')"
      class="margin-bottom-2"
      required
    >
      <Dropdown v-model="values.duration_format" :fixed-items="true">
        <DropdownItem
          v-for="[value, label] in durationFormats"
          :key="value"
          :name="label"
          :value="value"
        />
      </Dropdown>
    </FormGroup>
  </form>
</template>

<script>
import formElementForm from '@baserow/modules/builder/mixins/formElementForm'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput.vue'
import CustomStyleButton from '@baserow/modules/builder/components/elements/components/forms/style/CustomStyleButton'
import { DURATION_FORMATS } from '@baserow/modules/core/utils/duration'
import { BASEROW_FORMULA_FORMATS } from '@baserow/modules/core/formula/constants'

export default {
  name: 'DurationInputElementForm',
  components: { InjectedFormulaInput, CustomStyleButton },
  mixins: [formElementForm],
  data() {
    return {
      allowedValues: [
        'label',
        'default_value',
        'placeholder',
        'required',
        'duration_format',
        'styles',
      ],
      values: {
        label: {},
        default_value: {},
        placeholder: {},
        required: false,
        duration_format: 'h:mm',
        styles: {},
      },
      allowedFormats: BASEROW_FORMULA_FORMATS,
    }
  },
  computed: {
    /**
     * The example of the selected format, which the input shows to visitors
     * while the placeholder is left empty.
     */
    placeholderHint() {
      return (
        DURATION_FORMATS.get(this.values.duration_format)?.example ||
        this.$t('generalForm.placeholderPlaceholder')
      )
    },
    /**
     * The format choices with labels written the way formulas write them, so
     * `h:mm:ss.sss` reads `h:mm:ss.fff` like in `to_duration()`. The stored keys
     * keep the duration field's `s` notation.
     */
    durationFormats() {
      return Array.from(DURATION_FORMATS.entries()).map(
        ([value, { description }]) => [
          value,
          description.replace(
            /ss\.(s+)/,
            (_, fraction) => `ss.${'f'.repeat(fraction.length)}`
          ),
        ]
      )
    },
  },
}
</script>
