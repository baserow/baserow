<template>
  <Context
    ref="context"
    :class="{ 'context--loading-overlay': view._.loading }"
    overflow-scroll
    max-height-if-outside-viewport
    @shown="focus"
  >
    <form class="context__form" @submit.prevent="searchIfChanged">
      <div class="header__search-form">
        <FormInput
          ref="activeSearchTermInput"
          v-model="activeSearchTerm"
          size="large"
          icon-left="iconoir-search"
          :placeholder="$t('viewSearchContext.searchInRows')"
          class="margin-bottom-2"
          :can-clear="true"
        ></FormInput>
      </div>
      <div
        v-if="!alwaysHideRowsNotMatchingSearch"
        class="control control--align-right margin-bottom-0"
      >
        <SwitchInput
          v-model="hideRowsNotMatchingSearch"
          small
          @input="searchIfChanged"
        >
          {{ $t('viewSearchContext.hideNotMatching') }}
        </SwitchInput>
      </div>
    </form>
  </Context>
</template>

<script>
import debounce from 'lodash/debounce'

import { announce } from '@baserow/modules/core/utils/announcement'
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
      lastSearch: '',
      hideRowsNotMatchingSearch: true,
      lastHide: true,
      searchRequest: 0,
    }
  },
  watch: {
    'view.id'() {
      this.cancelSearch()
    },
    activeSearchTerm() {
      this.searchIfChanged()
    },
  },
  created() {
    this.queueServerSearch = debounce(this.serverSearchRefresh, 400)
    // Highlight locally without reading a new count on every keystroke.
    this.queueClientSearch = debounce(this.clientSideSearchRefresh, 10)
    this.queueAnnouncement = debounce(this.announceResults, 400)
  },
  beforeUnmount() {
    this.cancelSearch()
  },
  methods: {
    focus() {
      this.$nextTick(function () {
        this.$refs.activeSearchTermInput.focus()
      })
    },
    setActiveSearchTerm(value) {
      this.lastSearch = value
      this.lastHide = this.hideRowsNotMatchingSearch
      this.activeSearchTerm = value
      this.$emit('search-changed', this.activeSearchTerm)
      this.search(true)
    },
    searchIfChanged() {
      this.$emit('search-changed', this.activeSearchTerm)
      if (
        this.lastSearch === this.activeSearchTerm &&
        this.lastHide === this.hideRowsNotMatchingSearch
      ) {
        return
      }

      this.search()

      this.lastSearch = this.activeSearchTerm
      this.lastHide = this.hideRowsNotMatchingSearch
    },
    cancelSearch() {
      this.searchRequest++
      this.queueServerSearch.cancel()
      this.queueClientSearch.cancel()
      this.queueAnnouncement.cancel()
    },
    search(immediate = false) {
      this.cancelSearch()
      if (this.readOnly) {
        this.$emit('refresh', { activeSearchTerm: this.activeSearchTerm })
        return
      }

      // Turning off hiding first requires fetching the unfiltered rows.
      const wasHidingRows =
        this.$store.getters[
          `${this.storePrefix}view/${this.view.type}/isHidingRowsNotMatchingSearch`
        ]
      if (this.hideRowsNotMatchingSearch || wasHidingRows) {
        return immediate ? this.serverSearchRefresh() : this.queueServerSearch()
      }
      return immediate
        ? this.clientSideSearchRefresh()
        : this.queueClientSearch()
    },
    updateSearch(refreshMatchesOnClient) {
      return this.$store.dispatch(
        `${this.storePrefix}view/${this.view.type}/updateSearch`,
        {
          activeSearchTerm: this.activeSearchTerm,
          hideRowsNotMatchingSearch: this.hideRowsNotMatchingSearch,
          refreshMatchesOnClient,
          fields: this.fields,
        }
      )
    },
    async serverSearchRefresh() {
      const request = this.searchRequest
      await this.updateSearch(false)
      if (request === this.searchRequest) {
        this.$emit('refresh', {
          activeSearchTerm: this.activeSearchTerm,
          onSuccess: () => this.announceResults(request),
        })
      }
    },
    async clientSideSearchRefresh() {
      const request = this.searchRequest
      await this.updateSearch(true)
      if (request === this.searchRequest) {
        this.queueAnnouncement(request)
      }
    },
    announceResults(request) {
      if (request !== this.searchRequest) {
        return
      }
      const prefix = `${this.storePrefix}view/${this.view.type}/`
      if (!this.hideRowsNotMatchingSearch && this.activeSearchTerm) {
        // Highlight-only searches cover the loaded buffer, not the whole table.
        const rows = this.$store.getters[prefix + 'getAllRows']
        const count = rows.filter(
          (row) => row._.fieldSearchMatches.length > 0
        ).length
        announce(this.$t('viewSearchContext.loadedResults', { count }, count))
      } else {
        const count = this.$store.getters[prefix + 'getCount']
        announce(this.$t('viewSearchContext.results', { count }, count))
      }
    },
  },
}
</script>
