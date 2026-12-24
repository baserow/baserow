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

const SEARCH_DELAY = 400
const HIGHLIGHT_DELAY = 10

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
      loadingUnfilteredRows: false,
      searchRequest: 0,
    }
  },
  computed: {
    searchStore() {
      return `${this.storePrefix}view/${this.view.type}/`
    },
  },
  watch: {
    'view.id'() {
      this.cancelSearch()
      this.loadingUnfilteredRows = false
    },
  },
  beforeUnmount() {
    this.cancelSearch()
  },
  methods: {
    focus() {
      this.$nextTick(() => this.$refs.activeSearchTermInput?.focus())
    },
    // The toolbar clears immediately. Typing batches the server requests.
    setActiveSearchTerm(value, { immediate = true } = {}) {
      this.activeSearchTerm = value
      this.$emit('search-changed', value)
      this.search(immediate)
    },
    cancelSearch() {
      this.searchRequest++
      clearTimeout(this.pendingSearch)
      this.retractResult?.()
    },
    search(immediate = false) {
      this.cancelSearch()
      if (this.readOnly) {
        this.$emit('refresh', { activeSearchTerm: this.activeSearchTerm })
        return
      }

      // Vuex changes the search mode before the server returns the hidden rows.
      // Until they arrive a local count would only cover the previous subset.
      const local =
        !this.hideRowsNotMatchingSearch &&
        !this.loadingUnfilteredRows &&
        !this.$store.getters[this.searchStore + 'isHidingRowsNotMatchingSearch']
      if (immediate) {
        return this.refreshSearch(local)
      }
      this.pendingSearch = setTimeout(
        () => this.refreshSearch(local),
        local ? HIGHLIGHT_DELAY : SEARCH_DELAY
      )
    },
    async refreshSearch(refreshMatchesOnClient) {
      const { activeSearchTerm, hideRowsNotMatchingSearch, searchRequest } =
        this
      this.loadingUnfilteredRows =
        !refreshMatchesOnClient && !hideRowsNotMatchingSearch
      await this.$store.dispatch(this.searchStore + 'updateSearch', {
        activeSearchTerm,
        hideRowsNotMatchingSearch,
        refreshMatchesOnClient,
        fields: this.fields,
      })
      if (searchRequest !== this.searchRequest) {
        return
      }
      if (refreshMatchesOnClient) {
        // Highlight immediately, but wait for a pause before reading the count.
        this.pendingSearch = setTimeout(
          () => this.announceResults(),
          SEARCH_DELAY
        )
      } else {
        this.$emit('refresh', {
          activeSearchTerm,
          onSuccess: () => {
            if (searchRequest === this.searchRequest) {
              this.loadingUnfilteredRows = false
              this.announceResults()
            }
          },
        })
      }
    },
    announceResults() {
      const { getters } = this.$store
      const highlight = !this.hideRowsNotMatchingSearch && this.activeSearchTerm
      const count = highlight
        ? getters[this.searchStore + 'getAllRows'].filter(
            (row) => row._.fieldSearchMatches.length > 0
          ).length
        : getters[this.searchStore + 'getCount']
      const message = highlight
        ? this.$t('viewSearchContext.loadedResults', { count }, count)
        : this.$registry
            .get('view', this.view.type)
            .getSearchResultMessage(count)
      this.retractResult = this.$announcer.announce(message, {
        source: this.$el,
      })
    },
  },
}
</script>
