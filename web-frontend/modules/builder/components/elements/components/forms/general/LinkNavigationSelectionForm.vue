<template>
  <form @submit.prevent @keydown.enter.prevent>
    <FormGroup
      :label="$t('linkNavigationSelection.navigateTo')"
      small-label
      class="margin-bottom-2"
      required
    >
      <Dropdown v-model="navigateTo" :show-search="false">
        <template #selectedValue>
          <template v-if="destinationPage">
            <span
              v-tooltip:[tooltipOptions]="destinationPagePathWithParams"
              class="link-navigation-selection-form__navigate-option-page-name"
            >
              {{ destinationPage.name }}
            </span>
            <span
              v-tooltip:[tooltipOptions]="destinationPagePathWithParams"
              class="link-navigation-selection-form__navigate-option-page-path"
            >
              {{ destinationPagePathWithParams }}
            </span>
          </template>
          <span v-else>{{
            $t('linkNavigationSelection.navigateToCustom')
          }}</span>
        </template>

        <DropdownItem
          v-for="pageItem in pages"
          :key="pageItem.id"
          :value="pageItem.id"
          :name="pageItem.name"
        >
          {{ pageItem.name }} {{ getPagePathWithParams(pageItem) }}
        </DropdownItem>
        <DropdownItem
          :name="$t('linkNavigationSelection.navigateToCustom')"
          value="custom"
        ></DropdownItem>
      </Dropdown>
    </FormGroup>

    <FormGroup
      v-if="navigateTo === 'custom'"
      class="margin-bottom-2"
      :label="$t('linkNavigationSelection.url')"
      required
      small-label
    >
      <InjectedFormulaInput
        v-model="values.navigate_to_url"
        :placeholder="$t('linkNavigationSelection.urlPlaceholder')"
      />
    </FormGroup>
    <FormGroup v-if="destinationPage" class="margin-bottom-2" required>
      <template v-if="parametersInError">
        <Alert type="error">
          <p>
            {{ $t('linkNavigationSelection.paramsInErrorDescription') }}
          </p>
          <template #actions>
            <button
              class="alert__actions-button-text"
              @click.prevent="updatePageParameters"
            >
              {{ $t('linkNavigationSelection.paramsInErrorButton') }}
            </button>
          </template>
        </Alert>
      </template>
      <div v-else>
        <FormGroup
          v-for="param in values.page_parameters"
          :key="param.name"
          small-label
          :label="param.name"
          class="margin-bottom-2"
          required
          horizontal
        >
          <InjectedFormulaInput
            v-model="param.value"
            :placeholder="$t('linkNavigationSelection.paramPlaceholder')"
          />
        </FormGroup>
        <FormGroup
          v-for="param in values.query_parameters"
          :key="param.name"
          small-label
          :label="param.name"
          class="margin-bottom-2"
          required
          horizontal
        >
          <InjectedFormulaInput
            v-model="param.value"
            :placeholder="$t('linkNavigationSelection.paramPlaceholder')"
          />
        </FormGroup>
      </div>
    </FormGroup>
    <FormGroup
      small-label
      :label="$t('linkNavigationSelection.target')"
      :helper-text="
        destinationIsElementPage && hasModalOption
          ? $t('linkNavigationSelection.targetModalSamePage')
          : null
      "
      class="margin-bottom-2"
      required
    >
      <RadioGroup
        v-model="values.target"
        type="button"
        :options="linkNavigationSelectionTargetOptions"
      ></RadioGroup>
    </FormGroup>
  </form>
</template>

<script>
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import elementForm from '@baserow/modules/builder/mixins/elementForm'
import { pathParametersInError } from '@baserow/modules/builder/utils/params'
import { FF_BUILDER_PAGE_MODAL } from '@baserow/modules/core/plugins/featureFlags'

export default {
  name: 'LinkNavigationSelectionForm',
  components: {
    InjectedFormulaInput,
  },
  mixins: [elementForm],
  data() {
    return {
      parametersInError: false,
      allowedValues: [
        'navigation_type',
        'navigate_to_page_id',
        'navigate_to_url',
        'page_parameters',
        'query_parameters',
        'target',
      ],
      values: {
        navigation_type: 'page',
        navigate_to_page_id: null,
        navigate_to_url: {},
        page_parameters: [],
        query_parameters: [],
        target: 'self',
      },
      tooltipOptions: {
        contentClasses: ['tooltip__content--expandable'],
      },
    }
  },
  computed: {
    linkNavigationSelectionTargetOptions() {
      const options = [
        { value: 'self', label: this.$t('linkNavigationSelection.targetSelf') },
        {
          value: 'blank',
          label: this.$t('linkNavigationSelection.targetNewTab'),
        },
      ]
      // Only a page of the application can be displayed in a modal. A link that
      // already opens one keeps the option even when the feature is disabled.
      if (
        this.values.navigation_type === 'page' &&
        (this.$featureFlagIsEnabled(FF_BUILDER_PAGE_MODAL) ||
          this.values.target === 'modal')
      ) {
        // A page can't be displayed in a modal over itself: at runtime such a
        // link navigates instead, so the option is shown but disabled.
        options.push({
          value: 'modal',
          label: this.$t('linkNavigationSelection.targetModal'),
          ...(this.destinationIsElementPage && {
            disabled: true,
            title: this.$t('linkNavigationSelection.targetModalSamePage'),
          }),
        })
      }
      return options
    },
    hasModalOption() {
      return this.linkNavigationSelectionTargetOptions.some(
        ({ value }) => value === 'modal'
      )
    },
    destinationIsElementPage() {
      return (
        this.values.navigation_type === 'page' &&
        this.isElementPage(this.values.navigate_to_page_id)
      )
    },
    pages() {
      return this.$store.getters['page/getVisiblePages'](this.builder)
    },
    // The dropdown's selection is a projection of `values`, not a separate piece
    // of state. Deriving it (rather than mirroring it in `data`) means an
    // external change to `values` - e.g. the form mixin's `reset()` after an
    // undo/redo - is reflected automatically, while the write-back below only
    // runs on genuine user input. That keeps a re-sync from emitting a spurious
    // change (which, on undo, would register an action and discard the redo stack).
    navigateTo: {
      get() {
        if (this.values.navigation_type === 'page') {
          return this.values.navigate_to_page_id || ''
        }
        return 'custom'
      },
      set(value) {
        if (value === '') {
          this.values.navigation_type = 'page'
          this.values.navigate_to_page_id = null
          this.values.navigate_to_url = ''
        } else if (value === 'custom') {
          this.values.navigation_type = 'custom'
          this.values.navigate_to_page_id = null
          if (this.values.target === 'modal') {
            this.values.target = 'self'
          }
        } else if (!isNaN(value)) {
          this.values.navigation_type = 'page'
          this.values.navigate_to_page_id = value
          // Only on user input, so saved data doesn't emit a spurious change.
          if (this.values.target === 'modal' && this.isElementPage(value)) {
            this.values.target = 'self'
          }
          this.updatePageParameters()
        }
      },
    },
    destinationPage() {
      if (!isNaN(this.navigateTo)) {
        return this.pages.find(({ id }) => id === this.navigateTo)
      }
      return null
    },
    destinationPagePathWithParams() {
      if (!this.destinationPage) return ''
      return this.getPagePathWithParams(this.destinationPage)
    },
  },
  watch: {
    'destinationPage.path_params': {
      handler(value) {
        this.updatePageParameters()
        this.refreshParametersInError()
      },
      deep: true,
    },
    destinationPage(value) {
      this.updatePageParameters()
      // This means that the page select does not exist anymore
      if (value === undefined) {
        this.values.navigate_to_page_id = null
      }
    },
  },
  mounted() {
    this.updatePageParameters()
    this.refreshParametersInError()
  },
  methods: {
    /**
     * Whether the given page is the one the element is on. A shared page (the
     * header/footer elements' page) is displayed with every page, so it never
     * matches. False when `elementPage` isn't provided.
     */
    isElementPage(pageId) {
      if (!pageId || !this.elementPage || this.elementPage.shared) return false
      return Number(pageId) === Number(this.elementPage.id)
    },
    getPagePathWithParams(page) {
      const shortTypes = {
        text: '*',
        numeric: '#',
      }
      let path = page.path
      if (page.query_params.length) {
        path += `?${page.query_params
          .map((p) => `${p.name}=${shortTypes[p.type]}`)
          .join('&')}`
      }
      return path
    },
    refreshParametersInError() {
      this.parametersInError = pathParametersInError(this.values, this.pages)
    },
    updatePageParameters() {
      // Update path parameters
      this.values.page_parameters = (
        this.destinationPage?.path_params || []
      ).map(({ name }, index) => {
        const previousValue = this.values.page_parameters[index]?.value || {}
        return { name, value: previousValue }
      })

      // Update query parameters
      this.values.query_parameters = (
        this.destinationPage?.query_params || []
      ).map(({ name }, index) => {
        const previousValue = this.values.query_parameters[index]?.value || {}
        return { name, value: previousValue }
      })

      this.parametersInError = false
    },
  },
}
</script>
