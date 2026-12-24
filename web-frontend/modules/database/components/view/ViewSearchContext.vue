<template>
  <Context
    ref="context"
    :class="{ 'context--loading-overlay': view._.loading }"
    overflow-scroll
    max-height-if-outside-viewport
    @shown="focus"
  >
    <form class="context__form" @submit.prevent>
      <div class="header__search-form">
        <FormInput
          ref="activeSearchTermInput"
          :model-value="activeSearchTerm"
          size="large"
          icon-left="iconoir-search"
          :placeholder="$t('viewSearchContext.searchInRows')"
          class="margin-bottom-2"
          :can-clear="true"
          @update:model-value="
            setActiveSearchTerm($event, { immediate: false })
          "
        ></FormInput>
      </div>
      <div
        v-if="!alwaysHideRowsNotMatchingSearch"
        class="control control--align-right margin-bottom-0"
      >
        <SwitchInput
          v-model="hideRowsNotMatchingSearch"
          small
          @input="search()"
        >
          {{ $t('viewSearchContext.hideNotMatching') }}
        </SwitchInput>
      </div>
    </form>
  </Context>
</template>

<script>
import context from '@baserow/modules/core/mixins/context'

export default {
  name: 'ViewSearchContext',
  mixins: [context],
  props: {
    view: {
      type: Object,
      required: true,
    },
    fields: {
      type: Array,
      required: true,
    },
    readOnly: {
      type: Boolean,
      required: true,
    },
    storePrefix: {
      type: String,
      required: true,
    },
    alwaysHideRowsNotMatchingSearch: {
      type: Boolean,
      required: false,
      default: false,
    },
  },
  emits: ['refresh', 'search-changed'],
  data() {
    return {
      activeSearchTerm: '',
      hideRowsNotMatchingSearch: true,
      pendingSearch: null,
    }
  },
  beforeUnmount() {
    clearTimeout(this.pendingSearch)
  },
  methods: {
    focus() {
      this.$nextTick(function () {
        this.$refs.activeSearchTermInput.focus()
      })
    },
    setActiveSearchTerm(value, { immediate = true } = {}) {
      this.activeSearchTerm = value
      this.$emit('search-changed', value)
      this.search(immediate)
    },
    search(immediate = false) {
      clearTimeout(this.pendingSearch)
      if (this.readOnly) {
        this.$emit('refresh', { activeSearchTerm: this.activeSearchTerm })
        return
      }

      // Until the server has restored hidden rows, even a local search needs
      // fresh data. A cancelled search must not change that decision.
      const refreshMatchesOnClient =
        !this.hideRowsNotMatchingSearch &&
        !this.$store.getters[
          `${this.storePrefix}view/${this.view.type}/isHidingRowsNotMatchingSearch`
        ]
      if (immediate) {
        this.refreshSearch(refreshMatchesOnClient)
      } else {
        this.pendingSearch = setTimeout(
          () => this.refreshSearch(refreshMatchesOnClient),
          refreshMatchesOnClient ? 10 : 400
        )
      }
    },
    async refreshSearch(refreshMatchesOnClient) {
      const { activeSearchTerm, hideRowsNotMatchingSearch } = this
      await this.$store.dispatch(
        `${this.storePrefix}view/${this.view.type}/updateSearch`,
        {
          activeSearchTerm,
          hideRowsNotMatchingSearch,
          refreshMatchesOnClient,
          fields: this.fields,
        }
      )
      if (!refreshMatchesOnClient) {
        this.$emit('refresh', { activeSearchTerm })
      }
    },
  },
}
</script>
