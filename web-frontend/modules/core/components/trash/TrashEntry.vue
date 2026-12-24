<template>
  <div
    ref="member"
    class="trash-entry"
    :class="{ 'trash-entry--disabled': disabled }"
  >
    <div class="trash-entry__initials">
      {{ $filters.nameAbbreviation(trashEntry.user_who_trashed) }}
    </div>
    <div class="trash-entry__content">
      <div class="trash-entry__name">
        {{
          $t('trashEntry.name', {
            user: trashEntry.user_who_trashed || $t('trashEntry.deletedUser'),
            type: typeName,
            title: trashItemTitle,
            parent: trashEntry.parent_name
              ? $t('trashEntry.fromParent', { parent: trashEntry.parent_name })
              : '',
          })
        }}
      </div>
      <div class="trash-entry__deleted-at-display">{{ timeAgo }}</div>
      <ul v-if="trashEntry.names" class="trash-entry__items">
        <li v-for="(name, index) in firstNames" :key="index">
          {{ name }}
        </li>
        <li v-if="otherNamesCount">
          {{ $t('trashEntry.andMore', { count: otherNamesCount }) }}
        </li>
      </ul>
    </div>
    <div class="trash-entry__actions">
      <button
        v-if="!disabled"
        type="button"
        :data-restore-entry="trashEntry.id"
        :aria-label="$t('trashEntry.restoreNamed', { name: trashItemTitle })"
        :aria-disabled="trashEntry.loading"
        class="trash-entry__action"
        :class="{ 'trash-entry__action--loading': trashEntry.loading }"
        @click="emitRestoreIfNotLoading"
      >
        {{ trashEntry.loading ? '' : $t('trashEntry.restore') }}
      </button>
    </div>
  </div>
</template>

<script>
/**
 * Displays a specific TrashEntry with a button which will trigger the restoring of the
 * trashed entry. Shows extra information about the entry like it's name, who trashed it
 * , how long ago it was trashed etc.
 */
import moment from '@baserow/modules/core/moment'

export default {
  name: 'TrashEntry',
  props: {
    trashEntry: {
      type: Object,
      required: true,
    },
    disabled: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * Replaces the name derived from the trash item type, for entries whose type
     * is shared by items with different names, like applications.
     */
    trashItemTypeName: {
      type: String,
      required: false,
      default: null,
    },
  },
  emits: ['restore'],
  data() {
    return {}
  },
  computed: {
    timeAgo() {
      return moment.utc(this.trashEntry.trashed_at).fromNow()
    },
    typeName() {
      return (
        this.trashItemTypeName ||
        this.$t('trashType.' + this.trashEntry.trash_item_type)
      )
    },
    trashItemTitle() {
      if (this.trashEntry.name === '') {
        return this.$t('trashEntry.unnamed', {
          type: this.typeName,
          id: this.trashEntry.trash_item_id,
        })
      } else {
        return this.trashEntry.name
      }
    },
    firstNames() {
      return this.trashEntry.names.slice(0, 10)
    },
    otherNamesCount() {
      return this.trashEntry.names.length > 10
        ? this.trashEntry.names.length - 10
        : 0
    },
  },
  methods: {
    emitRestoreIfNotLoading() {
      if (!this.trashEntry.loading) {
        this.$emit('restore', this.trashEntry)
      }
    },
  },
}
</script>
