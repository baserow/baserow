<template>
  <div class="card-boolean">
    <i v-if="!!value" class="iconoir-check" aria-hidden="true"></i>
    <span class="visually-hidden">{{
      value ? $t('rowCardFieldBoolean.yes') : $t('rowCardFieldBoolean.no')
    }}</span>
  </div>
</template>

<script>
export default {
  name: 'RowCardFieldBoolean',
  height: 13,
  props: {
    value: {
      type: Boolean,
      default: false,
    },
  },
}
</script>
