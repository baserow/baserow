<template>
  <div>
    <Button
      v-if="isPublicView"
      size="tiny"
      type="secondary"
      :loading="openingPublicEditLink"
      class="forced-pointer-events-auto"
      @mousedown.stop
      @click="openPublicEditLink"
    >
      {{ $t('editRowLink.editRow') }}
    </Button>
    <Button
      v-else-if="value"
      :href="value"
      tag="a"
      target="_blank"
      rel="nofollow noopener noreferrer"
      size="tiny"
      type="secondary"
      class="forced-pointer-events-auto"
      @mousedown.stop
    >
      {{ $t('editRowLink.editRow') }}
    </Button>
    <Button v-else type="secondary" size="tiny" disabled>
      {{ $t('editRowLink.editRow') }}
    </Button>
  </div>
</template>

<script>
import formViewEditRowField from '@baserow/modules/database/mixins/formViewEditRowField'

export default {
  name: 'RowCardFieldFormViewEditRow',
  mixins: [formViewEditRowField],
  height: 26,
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
