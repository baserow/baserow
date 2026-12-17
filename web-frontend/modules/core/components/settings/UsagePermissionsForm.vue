<template>
  <FormGroup
    :label="
      $t(
        withEditPermissions
          ? 'usagePermissions.access'
          : 'usagePermissions.title'
      )
    "
    :small-label="smallLabel"
    :error-message="errorMessage"
    :helper-text="
      $t(
        withEditPermissions
          ? 'usagePermissions.accessDescription'
          : 'usagePermissions.description'
      )
    "
    class="margin-top-2 margin-bottom-2"
  >
    <p
      v-if="withEditPermissions && workspaceRole === 'edit'"
      class="margin-bottom-1"
    >
      {{ $t('usagePermissions.selectToRestrict') }}
    </p>
    <ShareScopeInput
      :model-value="withEditPermissions ? undefined : selectedOptions"
      :empty-selection-option="withEditPermissions ? null : everyoneOption"
      :workspace="workspace"
      :scope-type-name="$t('usagePermissions.integration')"
      :roles="pickableRoles"
      :assigned-roles="assignedRoles"
      :subjects="subjectsByType"
      :search="search"
      :loading="loading"
      selection-only
      @update:model-value="updateSelection"
      @add="addSubjects"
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
    </ShareScopeInput>
    <ScopeAccessList
      v-if="withEditPermissions"
      :items="accessItems"
      :roles="roles"
      :workspace="workspace"
      empty-title=""
      empty-description=""
      @role-updated="updateRole"
    />
    <Button
      v-if="withEditPermissions && currentUser"
      type="secondary"
      size="small"
      class="margin-top-1"
      @click.prevent="selectOnlyMe"
    >
      {{ $t('usagePermissions.onlyMe') }}
    </Button>
  </FormGroup>
</template>

<script>
import { UserSubjectType } from '@baserow/modules/core/subjectTypes'
import debounce from 'lodash/debounce'
import ShareScopeInput from '@baserow/modules/core/components/invitation/ShareScopeInput'
import ScopeAccessList from '@baserow/modules/core/components/invitation/ScopeAccessList'
import UsagePermissionsService from '@baserow/modules/core/services/usagePermissions'

export default {
  name: 'UsagePermissionsForm',
  components: { ShareScopeInput, ScopeAccessList },
  props: {
    withEditPermissions: { type: Boolean, default: false },
    scope: { type: Object, default: () => ({}) },
    currentUser: { type: Object, default: null },
    modelValue: { type: Object, required: true },
    workspace: { type: Object, required: true },
    errorMessage: { type: String, default: '' },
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
    /** Represent unrestricted use as an exclusive picker option. */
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
    /** Group search results by the subject types enabled in this workspace. */
    subjectsByType() {
      const byType = Object.fromEntries(
        this.subjectTypes.map((type) => [type.type, []])
      )
      for (const entry of this.subjects) {
        byType[entry.subject_type]?.push({
          id: entry.subject_id,
          name: entry.subject_name,
        })
      }
      return byType
    },
    selectedOptions() {
      const policy = this.modelValue.usage_permissions
      return policy?.length
        ? policy.map(this.subjectOption)
        : [this.everyoneOption]
    },
    /**
     * Offer the two access levels that can be assigned to individual
     * delegates.
     */
    roles() {
      return [
        {
          uid: 'edit',
          name: this.$t('usagePermissions.canEdit'),
          isVisible: true,
        },
        {
          uid: 'use',
          name: this.$t('usagePermissions.canUse'),
          isVisible: true,
        },
      ]
    },
    pickableRoles() {
      if (!this.withEditPermissions) return []
      // Everyone already has usage rights in this mode.
      return this.workspaceRole === 'use'
        ? this.roles.filter((role) => role.uid === 'edit')
        : this.roles
    },
    /**
     * Recover the workspace default from the two policies, including older
     * use-only restrictions.
     */
    workspaceRole() {
      const { usage_permissions: users, edit_permissions: editors } =
        this.modelValue
      if (!editors?.length) return users?.length ? 'existingEditors' : 'edit'
      return users?.length ? 'none' : 'use'
    },
    /** Show each subject once, giving edit access priority over use access. */
    delegates() {
      const items = new Map()
      const { edit_permissions: editors, usage_permissions: users } =
        this.modelValue
      for (const [uid, policy] of [
        ['edit', editors],
        ['use', users],
      ]) {
        for (const entry of policy || []) {
          const option = this.subjectOption(entry)
          if (!items.has(option.key))
            items.set(option.key, { ...option, roleUid: uid, entry })
        }
      }
      return [...items.values()]
    },
    assignedRoles() {
      return this.withEditPermissions
        ? Object.fromEntries(
            this.delegates.map((item) => [item.key, item.roleUid])
          )
        : {}
    },
    /**
     * Show the workspace default and stop the sole editor from removing
     * themselves.
     */
    accessItems() {
      const roles = [
        ...this.roles,
        {
          uid: 'none',
          name: this.$t('usagePermissions.noAccess'),
          isVisible: true,
        },
      ]
      // Older usage-only restrictions leave existing editors unrestricted.
      if (this.workspaceRole === 'existingEditors') {
        roles.push({
          uid: 'existingEditors',
          name: this.$t('usagePermissions.existingEditors'),
          isVisible: true,
        })
      }
      return [
        {
          ...this.everyoneOption,
          subtitle: null,
          roleUid: this.workspaceRole,
          roles,
          allowRemovingRole: false,
        },
        ...this.delegates.map((item) => ({
          ...item,
          disabled:
            item.roleUid === 'edit' &&
            this.modelValue.edit_permissions.length === 1 &&
            this.isCurrentUser(item.entry),
        })),
      ]
    },
    subjectTypes() {
      return this.$registry
        .getOrderedList('subject')
        .filter(
          (type) => type.canBeUsageDelegate && type.isEnabled(this.workspace)
        )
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
    isCurrentUser(entry) {
      return (
        entry.subject_type === UserSubjectType.getType() &&
        entry.subject_id === this.currentUser.id
      )
    },
    currentEditor() {
      return {
        subject_type: UserSubjectType.getType(),
        subject_id: this.currentUser.id,
        subject_name: this.currentUser.first_name,
      }
    },
    selectOnlyMe() {
      const me = this.currentEditor()
      this.$emit('update:modelValue', {
        ...this.modelValue,
        edit_permissions: [me],
        usage_permissions: [me],
      })
    },
    /** Apply the selected role to all new subjects in a single policy update. */
    addSubjects(options, roleUid) {
      const entries = options.map((option) => ({
        roleUid,
        entry: {
          subject_type: option.type,
          subject_id: option.id,
          subject_name: option.name,
        },
      }))
      this.saveAccess([...this.delegates, ...entries])
    },
    /** Update the workspace default separately from individual grants. */
    updateRole(item, roleUid) {
      if (item.key === this.everyoneOption.key) {
        this.saveAccess(this.delegates, roleUid)
        return
      }
      const updated = this.delegates.filter((row) => row.key !== item.key)
      if (roleUid) updated.push({ ...item, roleUid })
      this.saveAccess(updated)
    },
    /**
     * The API treats an empty policy as unrestricted. When the first grant
     * restricts access, keep the current editor and include editors in the
     * usage list so removing the last use-only grant never reopens access.
     */
    saveAccess(
      items,
      workspaceRole = this.workspaceRole === 'edit'
        ? 'none'
        : this.workspaceRole
    ) {
      const editors = items
        .filter((item) => item.roleUid === 'edit')
        .map((item) => item.entry)
      const users = items
        .filter((item) => item.roleUid === 'use')
        .map((item) => item.entry)
      if (
        workspaceRole === 'existingEditors' &&
        (editors.length || !users.length)
      ) {
        workspaceRole = 'none'
      }
      const restrictEdits = workspaceRole === 'none' || workspaceRole === 'use'
      const restrictUse =
        workspaceRole === 'none' || workspaceRole === 'existingEditors'
      const keepCurrentEditor =
        !this.modelValue.edit_permissions?.length &&
        this.workspace.permissions !== 'ADMIN' &&
        !editors.some(this.isCurrentUser)
      if (restrictEdits && (!editors.length || keepCurrentEditor)) {
        editors.unshift(this.currentEditor())
      }
      const grants = new Map()
      for (const entry of [...editors, ...users]) {
        grants.set(this.subjectOption(entry).key, entry)
      }
      this.$emit('update:modelValue', {
        ...this.modelValue,
        edit_permissions: restrictEdits ? editors : null,
        usage_permissions: restrictUse ? [...grants.values()] : null,
      })
    },
    /**
     * Build the registered subject option, falling back to its ID if unnamed.
     * @param {{subject_type: string, subject_id: number, subject_name?: string}} entry
     * @returns {Object} Picker option supplied by the registered subject type.
     */
    subjectOption(entry) {
      // A saved grant can outlive the plugin that provided its subject type.
      if (!this.$registry.exists('subject', entry.subject_type)) {
        return {
          key: `${entry.subject_type}:${entry.subject_id}`,
          type: entry.subject_type,
          id: entry.subject_id,
          name: this.$t('usagePermissions.unavailable', {
            id: entry.subject_id,
          }),
          icon: 'iconoir-lock',
        }
      }
      const type = this.$registry.get('subject', entry.subject_type)
      const subject = {
        id: entry.subject_id,
        name: entry.subject_name || String(entry.subject_id),
      }
      return {
        ...type.getInviteOption(subject),
        subtitle: type.getBadge(subject),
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
        ).fetchSubjects(this.workspace.id, page, this.search, this.scope)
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
