<template>
  <div ref="cell" class="grid-view__cell">
    <div class="grid-field-button">
      <Button
        v-if="isPublicView"
        type="secondary"
        size="tiny"
        :loading="openingPublicEditLink"
        @click="openPublicEditLink"
      >
        {{ $t('editRowLink.editRow') }}
      </Button>
      <Button
        v-else-if="value"
        tag="a"
        type="secondary"
        size="tiny"
        :href="value"
        target="_blank"
      >
        {{ $t('editRowLink.editRow') }}
      </Button>
      <Button v-else type="secondary" size="tiny" disabled>
        {{ $t('editRowLink.editRow') }}
      </Button>
    </div>
  </div>
</template>

<script>
import formViewEditRowField from '@baserow/modules/database/mixins/formViewEditRowField'

export default {
  name: 'FunctionalGridViewFieldFormViewEditRow',
  mixins: [formViewEditRowField],
  props: {
    row: { type: Object, required: true },
    field: { type: Object, required: true },
    value: {
      type: String,
      default: null,
    },
  },
}
</script>
