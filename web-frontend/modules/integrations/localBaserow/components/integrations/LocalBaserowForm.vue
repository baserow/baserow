<template>
  <div>
    <FormGroup :label="$t('localBaserowForm.subject')" required small-label>
      <PaginatedDropdown
        ref="subjectDropdown"
        class="local-baserow-form__subject"
        :value="authenticationSubject"
        :fetch-page="fetchIdentityPage"
        :add-empty-item="false"
        :initial-display-name="initialSubjectName"
        :include-display-name-in-selected-event="true"
        fetch-on-open
        refresh-on-open
        @input="setAuthenticationSubject"
      >
        <template #items="{ results }">
          <DropdownSection :title="userSubjectType.getTabDisplayName()">
            <DropdownItem
              :name="$t('localBaserowForm.currentUser')"
              :value="currentUserKey"
              :icon="userSubjectType.iconClass"
              :description="$t('localBaserowForm.currentUserDescription')"
            />
          </DropdownSection>
          <DropdownItem
            v-if="
              defaultValues.authorized_subject?.can_associate === false &&
              values.authorized_subject_id ===
                defaultValues.authorized_subject.id
            "
            :name="$t('integrationDropdown.restricted')"
            :value="authenticationSubject"
            disabled
          />
          <DropdownSection
            v-if="canBindIdentities"
            :title="$t('subjectType.identities')"
          >
            <DropdownItem
              v-for="identity in results"
              :key="identity.id"
              :name="identity.name"
              :value="identity.id"
              :icon="userSubjectType.identityIconClass"
              :description="identity.description"
            />
            <DropdownItem
              v-if="hasIdentities === false"
              :name="$t('localBaserowForm.noIdentities')"
              value="no-identities"
              disabled
            />
          </DropdownSection>
        </template>
        <template v-if="canCreateIdentity" #footer="{ hide }">
          <div class="select__footer">
            <button
              type="button"
              class="select__footer-button"
              @click="addIdentity(hide)"
            >
              <i class="iconoir-plus" aria-hidden="true"></i>
              {{ $t('localBaserowForm.addIdentity') }}
            </button>
          </div>
        </template>
      </PaginatedDropdown>
      <ManageIdentityModal
        v-if="canCreateIdentity"
        ref="identityModal"
        :workspace="workspace"
        @saved="identityCreated"
      />
      <template #helper>
        {{ $t('localBaserowForm.subjectMessage') }}
      </template>
    </FormGroup>
  </div>
</template>

<script>
import form from '@baserow/modules/core/mixins/form'
import PaginatedDropdown from '@baserow/modules/core/components/PaginatedDropdown'
import DropdownSection from '@baserow/modules/core/components/DropdownSection'
import IdentityService from '@baserow/modules/core/services/identity'
import ManageIdentityModal from '@baserow/modules/core/components/settings/identities/ManageIdentityModal'
import { UserSubjectType } from '@baserow/modules/core/subjectTypes.jsx'

export default {
  components: { PaginatedDropdown, DropdownSection, ManageIdentityModal },
  mixins: [form],
  props: {
    application: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      values: {
        authorized_subject_id:
          this.defaultValues.authorized_subject?.id || null,
        authorized_subject_type:
          this.defaultValues.authorized_subject?.type ||
          UserSubjectType.getType(),
      },
      allowedValues: ['authorized_subject_id', 'authorized_subject_type'],
      // Whether the workspace has identities, unknown until they're fetched.
      hasIdentities: null,
      // The name of the identity created here, shown as the selected subject.
      createdIdentityName: null,
    }
  },
  computed: {
    currentUserId() {
      return this.$store.getters['auth/getUserId']
    },
    userSubjectType() {
      return this.$registry.get('subject', UserSubjectType.getType())
    },
    currentUserKey() {
      return this.userSubjectType.getKey({ id: this.currentUserId })
    },
    canBindIdentities() {
      const { workspace } = this.application
      return this.$hasPermission('identity.update', workspace, workspace.id)
    },
    workspace() {
      return this.$store.getters['workspace/get'](this.application.workspace.id)
    },
    canCreateIdentity() {
      return (
        this.canBindIdentities &&
        !!this.workspace &&
        this.$hasPermission(
          'identity.create',
          this.workspace,
          this.workspace.id
        )
      )
    },
    initialSubjectName() {
      if (this.createdIdentityName !== null) {
        return this.createdIdentityName
      }
      const subject = this.defaultValues.authorized_subject
      if (subject?.can_associate === false) {
        return this.$t('integrationDropdown.restricted')
      }
      // A trashed identity isn't selectable, and an integration without a
      // subject acts as nobody, so show nothing selected and let the user pick
      // a subject.
      if (!subject || subject.trashed) {
        return null
      }
      const subjectType = this.$registry.get('subject', subject.type)
      if (subjectType.isCurrentUser(subject, this.currentUserId)) {
        return this.$t('localBaserowForm.currentUser')
      }
      return subjectType.getDisplayName(subject)
    },
    authenticationSubject() {
      const { authorized_subject_id: id, authorized_subject_type: type } =
        this.values
      if (!id) {
        return null
      }
      return this.$registry.get('subject', type).getKey({ id })
    },
  },
  methods: {
    /**
     * Fetches selectable workspace identities with their role as description,
     * none for a user who may not bind identities.
     */
    async fetchIdentityPage(page, search) {
      if (!this.canBindIdentities) {
        return { data: { count: 0, next: null, previous: null, results: [] } }
      }
      const workspaceId = this.application.workspace.id
      const [response, roles] = await Promise.all([
        IdentityService(this.$client).listPage(workspaceId, {
          page,
          search,
          forSelection: true,
        }),
        this.fetchRoles(workspaceId),
      ])
      if (!search) {
        this.hasIdentities = response.data.count > 0
      }
      const results = response.data.results.map((identity) => {
        const role = roles.find(({ uid }) => uid === identity.role_uid)
        return {
          id: this.userSubjectType.getKey(identity),
          subject_id: identity.id,
          name: identity.name,
          description: role
            ? this.$t('localBaserowForm.identityRole', { role: role.name })
            : null,
        }
      })
      return { ...response, data: { ...response.data, results } }
    },
    /**
     * The roles of the workspace, to name the role of each identity. The
     * identities are listed without them if they can't be fetched.
     */
    async fetchRoles(workspaceId) {
      const workspace = this.$store.getters['workspace/get'](workspaceId)
      try {
        await this.$store.dispatch('workspace/fetchRoles', workspace)
      } catch {
        return []
      }
      return workspace._.roles || []
    },
    setAuthenticationSubject({ value, item }) {
      if (value === this.currentUserKey) {
        this.values.authorized_subject_id = this.currentUserId
        this.values.authorized_subject_type = UserSubjectType.getType()
      } else {
        this.values.authorized_subject_id = item.subject_id
        this.values.authorized_subject_type = UserSubjectType.getType()
      }
    },
    addIdentity(hide) {
      hide()
      this.$refs.identityModal.show()
    },
    /**
     * Selects the identity just created in the modal. The dropdown reloads the
     * identities each time it opens, so it lists the new one too.
     */
    async identityCreated(identity) {
      this.values.authorized_subject_id = identity.id
      this.values.authorized_subject_type = UserSubjectType.getType()
      this.createdIdentityName = identity.name
      await this.$nextTick()
      this.$refs.subjectDropdown?.clear()
    },
  },
}
</script>
