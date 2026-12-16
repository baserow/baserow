<template>
  <div class="general-side-panel">
    <Alert
      v-if="elementFormVisible && elementType.isFormElement"
      type="info-primary"
      class="margin-top-1 margin-bottom-2"
    >
      <template #title>{{ $t('elementForms.formValidationTitle') }}</template>
      {{ $t('elementForms.formValidationHint') }}
    </Alert>
    <component
      :is="elementType.generalFormComponent"
      v-if="elementFormVisible"
      :key="`element-form-${element.id}`"
      ref="panelForm"
      class="element-form"
      :default-values="defaultValues"
      @values-changed="onChange($event)"
    />
    <CustomStyleForm
      v-else
      :key="`style-form-${element.id}`"
      :custom-styles-context="customStylesContext"
      @hide="elementFormVisible = true"
      @values-changed="onThemeValuesChanged($event)"
    />
  </div>
</template>

<script>
import elementSidePanel from '@baserow/modules/builder/mixins/elementSidePanel'
import CustomStyleForm from '@baserow/modules/builder/components/elements/components/forms/style/CustomStyleForm'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'

export default {
  name: 'GeneralSidePanel',
  components: { CustomStyleForm },
  mixins: [elementSidePanel],
  provide() {
    const provided = {
      openCustomStyleForm: this.handleOpenCustomStyleForm,
    }
    if (this.elementType?.isFormElement) {
      provided.applicationContext = {
        ...this.applicationContext,
        element: this.element,
        page: this.elementPage,
        // The formulas edited here are the form element's own, so they read
        // only the form elements placed before it, never itself or a later
        // one.
        dataScope: DATA_SCOPES.PRECEDING_FORM_DATA,
      }
    }
    return provided
  },
  data() {
    return {
      elementFormVisible: true,
      customStylesContext: {
        theme: {},
        styleKey: '',
        extraArgs: null,
        defaultStyleValues: {},
        configBlockTypes: [],
        // Optional callback to allow the form component to
        // modify the final object before sending it to onChange.
        onStylesChanged: null,
      },
    }
  },
  created() {
    // Reset the form when the *same* element's realtime version advances (an
    // undo/redo or another user's change). Comparing the version — rather than just
    // reading the `viaRealtime` flag, which stays set until the next local edit —
    // ensures we only reset on a genuinely new realtime event. A changed element id
    // means the selection changed (the form remounts via `:key`). Runs post-flush so
    // the form's `defaultValues` reflect the change first.
    this.$watch(
      () => [this.element?.id, this.element?._?.realtimeVersion],
      ([id, version], [oldId, oldVersion]) => {
        if (
          id === oldId &&
          version !== oldVersion &&
          this.element?._?.viaRealtime
        ) {
          this.$refs.panelForm?.reset?.(true)
        }
      },
      { flush: 'post' }
    )
  },
  methods: {
    /**
     * The handler that is injected into the element's general form
     * component. When one of the element form's `CustomStyleButton` are
     * clicked, this function is called with an object that contains the
     * context needed to render the `CustomStyleForm`.
     */
    handleOpenCustomStyleForm(newCustomStylesContext) {
      this.customStylesContext = newCustomStylesContext
      this.elementFormVisible = !this.elementFormVisible
    },
    /**
     * Called when the values in the `CustomStyleForm` change. If the form
     * component provided an onStylesChanged callback, use that to build the
     * update object. Otherwise, apply to root element styles (default behavior).
     */
    onThemeValuesChanged(newStyleValues) {
      const { styleKey, onStylesChanged } = this.customStylesContext

      // The default behaviour is to just update the styles on the root element.
      let updatedElement = {
        styles: {
          ...this.element.styles,
          [styleKey]: newStyleValues,
        },
      }
      if (onStylesChanged) {
        // If we have an onStylesChanged callback, use that to build the final update
        // object. This is probably going to be for a table element's field styles.
        updatedElement = onStylesChanged(
          newStyleValues,
          this.customStylesContext
        )
      }
      this.onChange(updatedElement)
      // Update the context so that other theme blocks
      // are aware of the new default style values.
      this.customStylesContext.defaultStyleValues = newStyleValues
    },
  },
}
</script>
