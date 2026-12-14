<template>
  <Context
    ref="context"
    class="field-context"
    :horizontal-viewport-margin="8"
    max-height-if-outside-viewport
    @shown="onClick"
    @hidden="onHidden"
  >
    <div class="field-context__content">
      <FieldForm
        ref="form"
        :table="table"
        :view="view"
        :forced-type="forcedType"
        :all-fields-in-table="allFieldsInTable"
        :default-values="defaultValues"
        :database="database"
        @submitted="submit"
        @keydown-enter="$refs.submitButton.focus()"
        @field-type-changed="handleFileTypeChanged"
      />

      <div
        class="context__footer context__form-footer-actions--multiple-actions"
      >
        <span class="context__form-footer-actions--alight-left">
          <ButtonText
            v-if="!showDescription"
            ref="showDescription"
            tag="a"
            class="button-text--no-underline"
            icon="iconoir-plus"
            type="secondary"
            @click="showDescriptionField"
          >
            {{ $t('fieldForm.addDescription') }}
          </ButtonText>
        </span>
        <Button
          ref="submitButton"
          type="primary"
          :loading="loading"
          :disabled="loading"
          @click="$refs.form.submit()"
        >
          {{ $t('action.create') }}
        </Button>
      </div>
    </div>
  </Context>
</template>

<script>
import context from '@baserow/modules/core/mixins/context'
import FieldForm from '@baserow/modules/database/components/field/FieldForm'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { createNewUndoRedoActionGroupId } from '@baserow/modules/database/utils/action'
import { applyFieldSaveOfClosedEditor } from '@baserow/modules/database/utils/field'
import ViewService from '@baserow/modules/database/services/view'

export default {
  name: 'CreateFieldContext',
  components: { FieldForm },
  mixins: [context],
  props: {
    table: {
      type: Object,
      required: true,
    },
    view: {
      type: Object,
      required: true,
    },
    applyInitialFieldOptions: {
      type: Boolean,
      required: false,
      default: false,
    },
    forcedType: {
      type: [String, null],
      required: false,
      default: null,
    },
    allFieldsInTable: {
      type: Array,
      required: true,
    },
    database: {
      type: Object,
      required: true,
    },
  },
  emits: ['field-created', 'field-created-callback-done', 'shown'],
  data() {
    return {
      loading: false,
      showDescription: false,
      // The field a failed save left behind, with the group its creation was
      // part of. A retry saves what is left of it rather than a second field.
      createdField: null,
      createdActionGroupId: null,
      // A close that arrived while a save was running. It is reported once the
      // save settles, since `@hidden` does not fire a second time.
      hidePending: false,
      defaultValues: {
        name: '',
        type: this.forcedType || '',
        description: null,
      },
    }
  },
  methods: {
    async submit(values) {
      if (this.createdField !== null) {
        return await this.retry(values)
      }
      this.loading = true
      // Leaving the page mid save unmounts the editor and clears the ref.
      const form = this.$refs.form

      const type = values.type
      delete values.type
      const actionGroupId = createNewUndoRedoActionGroupId()
      try {
        const {
          forceCreateCallback,
          fetchNeeded,
          newField,
          undoRedoActionGroupId,
        } = await this.$store.dispatch('field/create', {
          type,
          values,
          table: this.table,
          forceCreate: false,
          undoRedoActionGroupId: actionGroupId,
        })

        // The field has an id now, so its actions can be saved. A failure here
        // must not roll the field back, so it is only surfaced.
        let actionsSaved = true
        try {
          await form.afterFieldSaved(newField.id, {
            undoRedoActionGroupId,
          })
        } catch (error) {
          actionsSaved = false
          notifyIf(error, 'field')
        }
        if (!actionsSaved) {
          this.createdField = newField
          this.createdActionGroupId = undoRedoActionGroupId
          // The form checks its name against the table's fields, which now
          // include this one, so a retry would clash with itself.
          this.defaultValues.id = newField.id
        }
        // Read after the save, so it reflects what actually persisted.
        const valuesAfterSave = form.fieldValuesAfterSave()

        const callback = async () => {
          if (!this.isFieldInStore(newField)) {
            await forceCreateCallback()
          }
          // Only once the response is committed, since it carries a
          // `has_workflow_actions` computed before the actions existed.
          if (valuesAfterSave !== null) {
            await this.$store.dispatch('field/setItemValues', {
              id: newField.id,
              values: valuesAfterSave,
            })
          }
          this.loading = false
          // Closing would discard the edits that did not make it, with only a
          // toast to say so. The editor stays open on them to be retried,
          // unless it was already closed while this was running.
          if (!actionsSaved) {
            this.flushPendingHide()
            return
          }
          this.hidePending = false
          this.$refs.form?.reset()
          this.hide()
          await this.reportFieldCreated({ newField, undoRedoActionGroupId })
        }
        await this.emitFieldCreated(
          { callback, newField, fetchNeeded },
          undoRedoActionGroupId
        )
      } catch (error) {
        this.loading = false
        this.flushPendingHide()
        const handledByForm = this.$refs.form?.handleErrorByForm(error)
        if (!handledByForm) {
          notifyIf(error, 'field')
        }
      }
    },
    /**
     * Saves what a failed create left behind. The field itself was made, so its
     * values are patched and the actions saved against it, rather than making a
     * second field.
     */
    async retry(values) {
      this.loading = true
      const form = this.$refs.form
      const field = this.createdField
      const type = values.type
      delete values.type

      const undoRedoActionGroupId = this.createdActionGroupId
      try {
        // Sent under the group the create used, or undoing the create trashes
        // the field and leaves this patch nothing to undo.
        const forceUpdateCallback = await this.$store.dispatch('field/update', {
          field,
          type,
          values,
          forceUpdate: false,
          undoRedoActionGroupId,
        })

        let actionsSaved = true
        try {
          await form.afterFieldSaved(field.id, {
            undoRedoActionGroupId,
          })
        } catch (error) {
          actionsSaved = false
          notifyIf(error, 'field')
        }
        // Read after the save, so it reflects what actually persisted.
        const valuesAfterSave = form.fieldValuesAfterSave()

        const callback = async () => {
          await forceUpdateCallback()
          if (valuesAfterSave !== null) {
            await this.$store.dispatch('field/setItemValues', {
              id: field.id,
              values: valuesAfterSave,
            })
          }
          this.loading = false
          if (!actionsSaved) {
            this.flushPendingHide()
            return
          }
          // Reported here rather than left to `onHidden`, which would hand the
          // parent the copy taken before this retry patched it.
          this.hidePending = false
          this.createdField = null
          this.createdActionGroupId = null
          delete this.defaultValues.id
          this.$refs.form?.reset()
          this.hide()
          await this.reportFieldCreated({
            newField: this.$store.getters['field/get'](field.id) ?? field,
            undoRedoActionGroupId,
          })
        }
        // The same event the create path emits, so the parent refreshes its
        // rows before the change is committed. A retry can change the type,
        // which is when reading rows against the old column goes wrong.
        await this.emitFieldCreated(
          {
            callback,
            newField: field,
            fetchNeeded: this.$registry
              .get('field', type)
              .shouldFetchDataWhenAdded(),
          },
          undoRedoActionGroupId
        )
      } catch (error) {
        this.loading = false
        this.flushPendingHide()
        if (!this.$refs.form?.handleErrorByForm(error)) {
          notifyIf(error, 'field')
        }
      }
    },
    /**
     * A retry that is abandoned still made a field, so the view is told about
     * it and the next open starts a new one.
     */
    onHidden() {
      // A save still running reports the field itself once it settles, and
      // reporting it here as well would hand the parent two of the same
      // field. Held rather than dropped: a save whose actions then fail
      // reports nothing, and it is only then that a field is left behind. The
      // check comes first for that reason: on a first attempt there is nothing
      // to report yet, and by the time there is, `@hidden` has been and gone.
      if (this.loading) {
        this.hidePending = true
        return
      }
      if (this.createdField === null) {
        return
      }
      this.reportCreatedField()
    },
    /**
     * Hands the field a failed save left behind to the view, and forgets it so
     * the next open starts a new one.
     */
    reportCreatedField() {
      const newField = this.createdField
      const undoRedoActionGroupId = this.createdActionGroupId
      this.hidePending = false
      this.createdField = null
      this.createdActionGroupId = null
      delete this.defaultValues.id
      this.$refs.form?.reset()
      return this.reportFieldCreated({ newField, undoRedoActionGroupId })
    },
    /**
     * Once the person has left, nobody listens to the editor, so the table is
     * refreshed with the field as for one made elsewhere. A table no longer
     * loaded has nothing to refresh, so only the view it was made in is told.
     */
    async emitFieldCreated(event, undoRedoActionGroupId) {
      if (!this.$.isUnmounted) {
        this.$emit('field-created', event)
        return
      }
      const reportDropped = () =>
        this.reportFieldCreated({
          newField: event.newField,
          undoRedoActionGroupId,
        })
      const applied = await applyFieldSaveOfClosedEditor(this, this.table, {
        newField: this.isFieldInStore(event.newField)
          ? undefined
          : event.newField,
        includeFieldOptions: true,
        callback: event.callback,
        dropped: reportDropped,
      })
      if (!applied) {
        await reportDropped()
      }
    },
    /**
     * Going back to the table while the save runs fetches its fields, the new
     * one included.
     */
    isFieldInStore(field) {
      return this.$store.getters['field/get'](field.id) !== undefined
    },
    /**
     * Tells the view the field was made in that it is done. Once the person has
     * left, nobody listens, so a host that applies the view's initial field
     * options has them applied here instead: through the page store while the
     * view is still open, else on the server only.
     */
    async reportFieldCreated({ newField, undoRedoActionGroupId }) {
      if (!this.$.isUnmounted) {
        this.$emit('field-created-callback-done', {
          newField,
          undoRedoActionGroupId,
        })
        return
      }
      if (!this.applyInitialFieldOptions) {
        return
      }
      const values = this.$registry
        .get('view', this.view.type)
        .getInitialFieldOptionsForView(this.view)
      if (!values) {
        return
      }
      try {
        if (this.$store.getters['view/getSelectedId'] === this.view.id) {
          await this.$store.dispatch(
            `page/view/${this.view.type}/updateFieldOptionsOfField`,
            { field: newField, values, oldValues: {}, undoRedoActionGroupId }
          )
        } else {
          await ViewService(this.$client).updateFieldOptions({
            viewId: this.view.id,
            values: { field_options: { [newField.id]: values } },
            undoRedoActionGroupId,
          })
        }
      } catch (error) {
        notifyIf(error, 'view')
      }
    },
    /**
     * Runs the close that arrived mid save, or the unmount, now that the save
     * has settled.
     */
    flushPendingHide() {
      const closed = this.hidePending || this.$.isUnmounted
      if (closed && this.createdField !== null) {
        this.reportCreatedField()
      }
      this.hidePending = false
    },
    showFieldTypesDropdown(target) {
      this.$refs.form.showFieldTypesDropdown(target)
    },
    showDescriptionField(evt) {
      this.hideDescriptionLink()
      this.$refs.form.showDescriptionField()
      evt.stopPropagation()
      evt.preventDefault()
    },
    hideDescriptionLink() {
      this.showDescription = true
    },
    onShow() {
      // Opened again, so a close held from an earlier save no longer applies.
      this.hidePending = false
      this.showDescription = this.$refs.form.isDescriptionFieldNotEmpty()
    },
    onClick($event) {
      this.onShow()
      this.$emit('shown', $event)
    },
    handleFileTypeChanged(event) {},
  },
}
</script>
