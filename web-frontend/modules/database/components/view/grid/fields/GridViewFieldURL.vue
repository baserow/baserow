<template>
  <div
    ref="cell"
    class="grid-view__cell active"
    :class="{
      editing: editing,
      invalid: editing && !valid,
    }"
    @contextmenu="stopContextIfEditing($event)"
  >
    <div v-show="!editing" class="grid-field-text">
      <a
        :href="getHref(value)"
        target="_blank"
        rel="nofollow noopener noreferrer"
        >{{ value }}</a
      >
    </div>
    <template v-if="editing">
      <input
        ref="input"
        v-model="copy"
        type="text"
        class="grid-field-text__input"
      />
      <div v-show="!valid" class="grid-view__cell-error align-right">
        {{ error }}
      </div>
    </template>
  </div>
</template>

<script>
import gridFieldText from '@baserow/modules/database/mixins/gridFieldText'
import { ensureUrlProtocol } from '@baserow/modules/core/utils/url'

export default {
  mixins: [gridFieldText],
  methods: {
    getHref(value) {
      return ensureUrlProtocol(value)
    },
  },
}
</script>
