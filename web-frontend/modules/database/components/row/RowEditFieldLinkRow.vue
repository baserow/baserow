<template>
  <div class="control__elements">
    <ul class="field-link-row__items">
      <li
        v-for="item in visibleValues"
        :key="item.id"
        class="field-link-row__item"
      >
        <button
          v-if="canOpenLinkedRow"
          type="button"
          class="field-link-row__name field-link-row__name--button"
          :class="{ 'field-link-row__name--unnamed': isUnnamed(item) }"
          @click.prevent="showForeignRowModal(item)"
        >
          {{ linkedRowName(item) }}
        </button>
        <span
          v-else
          class="field-link-row__name"
          :class="{ 'field-link-row__name--unnamed': isUnnamed(item) }"
        >
          {{ linkedRowName(item) }}
        </span>
        <span
          v-if="itemLoadingId === item.id"
          class="field-link-row__loading"
        ></span>
        <button
          v-else-if="!shouldFetchRow && !readOnly && canAccessLinkedTable"
          type="button"
          class="field-link-row__remove"
          :aria-label="
            $t('rowEditFieldLinkRow.removeLink', { name: linkedRowName(item) })
          "
          @click.prevent.stop="removeValue($event, value, item.id)"
        >
          <i class="iconoir-xmark"></i>
        </button>
      </li>
      <li
        v-if="shouldFetchRow && isFetchingRow"
        class="field-link-row__item field-link-row__item--loading"
      >
        <div class="loading"></div>
      </li>
    </ul>
    <button
      v-if="!shouldFetchRow && !readOnly && canAddValue && canAccessLinkedTable"
      type="button"
      class="add"
      @click.prevent="showSelectModal()"
    >
      <i class="iconoir-plus add__icon"></i>
      {{ $t('rowEditFieldLinkRow.addLink') }}
    </button>
    <div v-show="removingRelationships" class="error">
      {{ $t('rowEditFieldLinkRow.keepOnlyOneValue') }}
    </div>
    <div v-show="touched && !valid" class="error">
      {{ error }}
    </div>
    <SelectRowModal
      v-if="!readOnly && canAccessLinkedTable"
      ref="selectModal"
      :table-id="field.link_row_table_id"
      :view-id="field.link_row_limit_selection_view_id"
      :value="value"
      :multiple="field.link_row_multiple_relationships"
      :new-row-presets="presetsForNewRowInLinkedTable"
      :persistent-field-options-key="getPersistentFieldOptionsKey(field.id)"
      @hidden="returnFocus()"
      @vue:unmounted="releaseRowBehind()"
      @selected="addValue(value, $event)"
      @unselected="removeValue({}, value, $event.row.id)"
    ></SelectRowModal>
    <ForeignRowEditModal
      v-if="!readOnly && !isInForeignRowEditModal && canAccessLinkedTable"
      ref="rowEditModal"
      :table-id="field.link_row_table_id"
      :fields-sortable="false"
      :can-modify-fields="false"
      :read-only="readOnly"
      @hidden="returnFocus()"
      @vue:unmounted="releaseRowBehind()"
      @refresh-row="$emit('refresh-row')"
    ></ForeignRowEditModal>
  </div>
</template>

<script>
import { getPersistentFieldOptionsKey } from '@baserow/modules/database/utils/field'
import rowEditField from '@baserow/modules/database/mixins/rowEditField'
import arrayLoading from '@baserow/modules/database/mixins/arrayLoading'
import linkRowField from '@baserow/modules/database/mixins/linkRowField'
import SelectRowModal from '@baserow/modules/database/components/row/SelectRowModal'
import ForeignRowEditModal from '@baserow/modules/database/components/row/ForeignRowEditModal'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { focusWithin } from '@baserow/modules/core/utils/dom'
import { useReturnFocus } from '@baserow/modules/core/composables/useReturnFocus'

export default {
  components: { SelectRowModal, ForeignRowEditModal },
  mixins: [rowEditField, linkRowField, arrayLoading],
  emits: ['refresh-row'],
  setup() {
    return { openerFocus: useReturnFocus() }
  },
  data() {
    return {
      itemLoadingId: -1,
    }
  },
  computed: {
    /**
     * If this component is a child of the `ForeignRowEditModal`, then we don't want to
     * open another ForeignRowEditModal when clicking on a relationship. This is because
     * we don't support that yet. Mainly because of real-time collaboration reasons.
     */
    isInForeignRowEditModal() {
      let parent = this.$parent
      while (parent) {
        if (parent.$options.name === ForeignRowEditModal.name) {
          return true
        }
        parent = parent.$parent
      }
      return false
    },
    canOpenLinkedRow() {
      return (
        !this.readOnly &&
        !this.isInForeignRowEditModal &&
        this.canAccessLinkedTable
      )
    },
  },
  methods: {
    isUnnamed(item) {
      return item.value === null || item.value === ''
    },
    linkedRowName(item) {
      return (
        item.value ||
        this.$t('gridViewFieldLinkRow.unnamed', { value: item.id })
      )
    },
    getPersistentFieldOptionsKey(fieldId) {
      return getPersistentFieldOptionsKey(fieldId)
    },
    removeValue(...args) {
      linkRowField.methods.removeValue.call(this, ...args)
      this.touch()
    },
    addValue(...args) {
      linkRowField.methods.addValue.call(this, ...args)
      this.touch()
    },
    async moveFocusTo(modal) {
      await this.$nextTick()
      const element = modal?.getTeleportedElement()
      if (element) {
        focusWithin(element)
        this.rowBehind = this.$el.closest('.modal__wrapper')
        this.rowBehind?.setAttribute('inert', '')
      }
    },
    releaseRowBehind() {
      this.rowBehind?.removeAttribute('inert')
      this.rowBehind = null
    },
    returnFocus() {
      this.releaseRowBehind()
      // The modal is removed a tick after it emits `hidden`.
      setTimeout(async () => {
        await this.$nextTick()
        this.openerFocus.restore()
        if (document.activeElement === document.body) {
          this.$el?.querySelector('button')?.focus()
        }
      })
    },
    showSelectModal() {
      this.openerFocus.remember()
      this.$refs.selectModal.show()
      this.moveFocusTo(this.$refs.selectModal)
    },
    async showForeignRowModal(item) {
      this.openerFocus.remember()
      this.itemLoadingId = item.id
      try {
        await this.$refs.rowEditModal.show(item.id)
        await this.moveFocusTo(this.$refs.rowEditModal)
      } catch (error) {
        notifyIf(error)
      }
      this.itemLoadingId = -1
    },
  },
}
</script>
