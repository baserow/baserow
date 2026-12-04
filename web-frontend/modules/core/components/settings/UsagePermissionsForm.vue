<template>
  <FormGroup
    :label="$t('usagePermissions.title')"
    :small-label="smallLabel"
    :helper-text="$t('usagePermissions.description')"
    class="margin-top-2 margin-bottom-2"
  >
    <InviteInput
      :model-value="selectedOptions"
      :empty-selection-option="everyoneOption"
      :workspace="workspace"
      :roles="[]"
      :options="options"
      :tabs="tabs"
      :loading="loading"
      :placeholder="$t('usagePermissions.search')"
      selection-only
      @update:model-value="updateSelection"
      @search="searchSubjects"
    >
      <template #results-footer>
        <div v-if="loading" class="loading margin-top-2 margin-bottom-2" />
        <Button
          v-else-if="hasMore"
          type="secondary"
          @click="loadSubjects(page + 1)"
        >
          {{ $t('usagePermissions.loadMore') }}
        </Button>
        <Alert v-if="loadError" type="error">
          {{ $t('usagePermissions.loadError') }}
          <Button type="secondary" @click="loadSubjects(1)">{{
            $t('action.retry')
          }}</Button>
        </Alert>
      </template>
    </InviteInput>
  </FormGroup>
</template>

<script>
import debounce from 'lodash/debounce'
import InviteInput from '@baserow/modules/core/components/invitation/InviteInput'
import UsagePermissionsService from '@baserow/modules/core/services/usagePermissions'

export default {
  name: 'UsagePermissionsForm',
  components: { InviteInput },
  props: {
    modelValue: { type: Object, required: true },
    workspace: { type: Object, required: true },
    smallLabel: { type: Boolean, default: false },
  },
  emits: ['update:modelValue'],
  data() {
    return {
      subjects: [],
      loading: false,
      loadError: false,
      hasMore: false,
      page: 1,
      search: '',
      requestGeneration: 0,
    }
  },
  computed: {
    policy() {
      return this.modelValue.usage_permissions?.length
        ? this.modelValue.usage_permissions
        : null
    },
    everyoneOption() {
      return {
        key: 'everyone',
        type: 'everyone',
        name: this.$t('usagePermissions.everyone'),
        subtitle: this.$t('usagePermissions.everyoneDescription'),
        search: '',
        exclusive: true,
        icon: 'iconoir-globe',
        color: 'neutral',
      }
    },
    options() {
      return [
        this.everyoneOption,
        ...this.subjects.map((entry) => ({
          ...this.subjectOption(entry),
          // The server can match email addresses not included in the display payload.
          search: `${entry.subject_name} ${this.search}`,
        })),
      ]
    },
    selectedOptions() {
      return this.policy === null
        ? [this.everyoneOption]
        : this.policy.map(this.subjectOption)
    },
    tabs() {
      return ['auth.User', 'baserow_enterprise.Team']
        .filter((type) =>
          this.$registry.getList('subject').some((entry) => entry.type === type)
        )
        .map((type) => ({
          value: type,
          label: this.$registry.get('subject', type).getPluralTypeDisplayName(),
        }))
    },
  },
  created() {
    this.debouncedSearch = debounce(() => this.loadSubjects(1), 300)
  },
  mounted() {
    this.loadSubjects(1)
  },
  beforeUnmount() {
    this.requestGeneration++
    this.debouncedSearch.cancel()
  },
  methods: {
    /**
     * Build the registered subject option, falling back to its ID if unnamed.
     * @param {{subject_type: string, subject_id: number, subject_name?: string}} entry
     * @returns {Object} Picker option supplied by the registered subject type.
     */
    subjectOption(entry) {
      const type = this.$registry.get('subject', entry.subject_type)
      const subject = {
        id: entry.subject_id,
        name: entry.subject_name || String(entry.subject_id),
      }
      return {
        ...type.getInviteOption(subject),
        subtitle: type.isUser() ? null : type.getTypeDisplayName(),
      }
    },
    /**
     * Emit delegates while preserving other form values; Everyone becomes null.
     * @param {Object[]} options Selected picker options.
     */
    updateSelection(options) {
      const policy =
        !options.length || options.some((option) => option.exclusive)
          ? null
          : options.map((option) => ({
              subject_type: option.type,
              subject_id: option.id,
              subject_name: option.name,
            }))
      this.$emit('update:modelValue', {
        ...this.modelValue,
        usage_permissions: policy,
      })
    },
    /**
     * Invalidate pending results before debouncing the new search.
     * @param {string} search
     */
    searchSubjects(search) {
      this.search = search
      this.subjects = []
      this.hasMore = false
      this.loading = true
      this.requestGeneration++
      this.debouncedSearch()
    },
    /**
     * Replace page one or append later pages, ignoring superseded requests.
     * Only the latest request may update loading/error state.
     * @param {number} page One-based page number.
     * @returns {Promise<void>}
     */
    async loadSubjects(page) {
      const generation = ++this.requestGeneration
      this.loading = true
      this.loadError = false
      try {
        const { data } = await UsagePermissionsService(
          this.$client
        ).fetchSubjects(this.workspace.id, page, this.search)
        if (generation !== this.requestGeneration) return
        this.subjects =
          page === 1 ? data.results : [...this.subjects, ...data.results]
        this.page = page
        this.hasMore = this.subjects.length < data.count
      } catch {
        if (generation === this.requestGeneration) this.loadError = true
      } finally {
        if (generation === this.requestGeneration) this.loading = false
      }
    },
  },
}
</script>
