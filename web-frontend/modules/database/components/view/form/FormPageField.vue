<template>
  <div ref="wrapper" class="form-view__field-wrapper">
    <div class="form-view__field">
      <div class="form-view__field-inner">
        <div class="form-view__field-name">
          <label :id="labelId" :for="inputId">{{ field.name }}</label>
          <span v-if="field.required" class="form-view__field-required">*</span>
        </div>
        <div
          v-if="field.description"
          :id="descriptionId"
          class="form-view__field-description"
        >
          <FormViewDescription
            :value="field.description"
            read-only
          ></FormViewDescription>
        </div>
        <component
          :is="selectedFieldComponent.component"
          :key="field.field.id"
          ref="field"
          :workspace-id="0"
          :slug="slug"
          :field="field.field"
          :value="value"
          :read-only="false"
          :required="field.required"
          :touched="field._.touched"
          v-bind="selectedFieldComponent.properties"
          @update="$emit('input', $event)"
          @touched="field._.touched = true"
        />
      </div>
    </div>
  </div>
</template>

<script>
import { provideRowField } from '@baserow/modules/database/composables/useRowField'
import FieldContext from '@baserow/modules/database/components/field/FieldContext'
import FormViewDescription from '@baserow/modules/database/components/view/form/FormViewDescription'
import { DEFAULT_FORM_VIEW_FIELD_COMPONENT_KEY } from '@baserow/modules/database/constants'

export default {
  name: 'FormPageField',
  components: { FieldContext, FormViewDescription },
  props: {
    slug: {
      type: String,
      required: true,
    },
    value: {
      required: true,
      validator: () => true,
    },
    field: {
      type: Object,
      required: true,
    },
  },
  emits: ['focussed', 'input'],
  setup: provideRowField,
  computed: {
    selectedFieldComponent() {
      const components = this.$registry
        .get('field', this.field.field.type)
        .getFormViewFieldComponents(this.field.field, this)
      return Object.prototype.hasOwnProperty.call(
        components,
        this.field.field_component
      )
        ? components[this.field.field_component]
        : components[DEFAULT_FORM_VIEW_FIELD_COMPONENT_KEY]
    },
  },
  methods: {
    focus() {
      this.$refs.wrapper.scrollIntoView({ behavior: 'smooth' })
      this.$emit('focussed')
    },
    isValid() {
      return this.$refs.field.isValid()
    },
  },
}
</script>
