<template>
  <div class="invitation-links">
    <h2 v-if="!targetType.getTitle(workspace, target)" class="box__title">
      {{ $t('inviteModal.linkTitle') }}
    </h2>
    <Error :error="error"></Error>
    <div v-if="loading" class="loading"></div>
    <div v-else-if="invitationLinks.length === 0" class="invitation-link-empty">
      <div class="invitation-link-empty__icon">
        <i class="iconoir-link"></i>
      </div>
      <h3 class="invitation-link-empty__title">
        {{ $t('inviteModal.linkEmptyTitle') }}
      </h3>
      <p class="invitation-link-empty__description">
        {{
          hasRoles
            ? $t('inviteModal.linkEmptyDescription')
            : $t('inviteModal.linkEmptyDescriptionNoRole')
        }}
      </p>
    </div>
    <template v-else>
      <div class="invitation-links__head">
        <div>{{ $t('inviteModal.linkName') }}</div>
        <div>
          {{ $t('inviteModal.linkInviteAs') }}
          <HelpIcon
            v-if="roleHelpText"
            :tooltip="roleHelpText"
            :tooltip-content-classes="['tooltip__content--expandable']"
          />
        </div>
        <div>{{ $t('inviteModal.linkColumn') }}</div>
      </div>
      <ul class="invitation-links__items">
        <li
          v-for="invitationLink in invitationLinks"
          :key="invitationLink.id"
          class="invitation-links__item"
        >
          <FormInput
            :ref="(el) => (nameRefs[invitationLink.id] = el)"
            class="invitation-links__name"
            :model-value="invitationLink.name"
            :placeholder="$t('inviteModal.linkNamePlaceholder')"
            :maxlength="255"
            @blur="updateName(invitationLink, $event.target.value)"
            @keydown.enter="$event.target.blur()"
          />
          <WorkspaceRoleSelector
            v-if="!hasRoles"
            :model-value="fixedRole?.uid ?? ''"
            :roles="fixedRole ? [fixedRole] : []"
            :workspace="workspace"
            :placeholder="$t('inviteModal.linkNoRole')"
            show-role-icons
            disabled
          />
          <WorkspaceRoleSelector
            v-else
            :model-value="invitationLink.permissions"
            :roles="roles"
            :workspace="workspace"
            show-role-icons
            @update:model-value="(uid) => updateRole(invitationLink, uid)"
          />
          <button
            type="button"
            class="invitation-links__url"
            :title="getUrl(invitationLink)"
            :aria-label="$t('inviteModal.linkCopy')"
            @click="copy(invitationLink)"
          >
            {{ getPath(invitationLink) }}
          </button>
          <div class="invitation-links__actions">
            <a
              v-tooltip="$t('inviteModal.linkCopy')"
              class="invitation-links__action"
              @click="copy(invitationLink)"
            >
              <i class="iconoir-copy"></i>
              <Copied
                :ref="(el) => (copiedRefs[invitationLink.id] = el)"
              ></Copied>
            </a>
            <a
              v-tooltip="
                invitationLink.has_password
                  ? $t('inviteModal.linkPasswordProtected')
                  : $t('inviteModal.linkAddPassword')
              "
              class="invitation-links__action"
              :class="{
                'invitation-links__action--active': invitationLink.has_password,
              }"
              @click="$refs.passwordModal.show(invitationLink)"
            >
              <i
                :class="
                  invitationLink.has_password
                    ? 'iconoir-lock'
                    : 'iconoir-lock-slash'
                "
              ></i>
            </a>
            <a
              v-tooltip="$t('inviteModal.linkDelete')"
              class="invitation-links__action"
              @click="$refs.deleteModal.show(invitationLink)"
            >
              <i class="iconoir-bin"></i>
            </a>
          </div>
        </li>
      </ul>
    </template>
    <ButtonFloating
      v-if="!loading"
      v-tooltip="$t('inviteModal.linkAdd')"
      :aria-label="$t('inviteModal.linkAdd')"
      type="secondary"
      position="absolute"
      icon="iconoir-plus"
      :loading="creating"
      :disabled="hasRoles && defaultRoleUid === null"
      @click="create"
    />
    <ConfirmModal
      ref="adminConfirmModal"
      :title="$t('invitationLinkAdminConfirmModal.title')"
      :message="targetType.getInvitationLinkAdminWarning(workspace, target)"
      :confirm-label="$t('invitationLinkAdminConfirmModal.confirm')"
      danger
      @hidden="pendingChange = null"
      @confirm="confirmPendingChange"
    />
    <InvitationLinkPasswordModal
      ref="passwordModal"
      :workspace="workspace"
      :target="target"
      :target-type="targetType"
      @updated="
        (invitationLink, updated) => Object.assign(invitationLink, updated)
      "
    />
    <InvitationLinkDeleteModal
      ref="deleteModal"
      :workspace="workspace"
      :target="target"
      :target-type="targetType"
      @deleted="removed"
    />
  </div>
</template>

<script>
import ConfirmModal from '@baserow/modules/core/components/modals/ConfirmModal'
import InvitationLinkDeleteModal from '@baserow/modules/core/components/invitation/InvitationLinkDeleteModal'
import InvitationLinkPasswordModal from '@baserow/modules/core/components/invitation/InvitationLinkPasswordModal'
import WorkspaceRoleSelector from '@baserow/modules/core/components/workspace/WorkspaceRoleSelector'
import error from '@baserow/modules/core/mixins/error'
import { copyToClipboard } from '@baserow/modules/core/utils/clipboard'

/**
 * Lists the permanent links that anyone can use to join the target, each with
 * a name and the role it grants, and lets the links be created, changed,
 * copied and deleted. Granting the admin role through a link and deleting a
 * link must be confirmed first. The links come from the target type, so only
 * targets supporting them get this route. A target without roles to choose
 * from, like a team that gives its own role, gets links without a role: the
 * route shows the role of the target in a disabled role selector.
 */
export default {
  name: 'LinkInvitationRoute',
  components: {
    ConfirmModal,
    InvitationLinkDeleteModal,
    InvitationLinkPasswordModal,
    WorkspaceRoleSelector,
  },
  mixins: [error],
  props: {
    workspace: {
      type: Object,
      required: true,
    },
    target: {
      type: Object,
      required: true,
    },
    targetType: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      loading: true,
      creating: false,
      invitationLinks: [],
      copiedRefs: {},
      nameRefs: {},
      pendingChange: null,
    }
  },
  computed: {
    roles() {
      return this.targetType.getRoles(this.workspace, this.target)
    },
    hasRoles() {
      return this.roles.length > 0
    },
    /**
     * The role that targets without roles to choose from give to everyone
     * joining through their links, shown in a disabled selector.
     */
    fixedRole() {
      return this.targetType.getInvitationLinkRole(this.workspace, this.target)
    },
    roleHelpText() {
      return this.hasRoles
        ? null
        : this.targetType.getInvitationLinkRoleHelpText(
            this.workspace,
            this.target
          )
    },
    /**
     * The role of a new link: the default role for invitations, or else the last
     * active one, which is the role with the least access.
     */
    defaultRoleUid() {
      const active = this.roles.filter((role) => !role.isDeactivated)
      return (
        active.find((role) => role.isDefaultForInvitations)?.uid ??
        active[active.length - 1]?.uid ??
        null
      )
    },
  },
  async mounted() {
    try {
      this.invitationLinks = await this.targetType.fetchInvitationLinks(
        this.workspace,
        this.target
      )
    } catch (error) {
      this.handleError(error)
    }
    this.loading = false
  },
  methods: {
    /**
     * Only the path is shown, which leaves room for the name and the role.
     * Copying the link gives the full URL.
     */
    getPath(invitationLink) {
      return this.$router.resolve({
        name: 'invitation-link',
        params: { slug: invitationLink.slug },
      }).href
    },
    getUrl(invitationLink) {
      return (
        this.$config.public.publicWebFrontendUrl + this.getPath(invitationLink)
      )
    },
    async copy(invitationLink) {
      try {
        await copyToClipboard(this.getUrl(invitationLink))
      } catch {
        this.$store.dispatch('toast/error', {
          title: this.$t('copied.linkFailedTitle'),
          message: this.$t('copied.linkFailedMessage'),
        })
        return
      }
      this.copiedRefs[invitationLink.id]?.show()
    },
    /**
     * Runs the change right away, unless it makes the link grant the admin role,
     * in which case it waits for the confirmation.
     */
    confirmIfAdmin(roleUid, change) {
      if (
        this.targetType.invitationLinkGrantsAdmin(
          this.workspace,
          this.target,
          roleUid
        )
      ) {
        this.pendingChange = change
        this.$refs.adminConfirmModal.show()
      } else {
        change()
      }
    },
    confirmPendingChange() {
      const change = this.pendingChange
      this.pendingChange = null
      this.$refs.adminConfirmModal.hide()
      change?.()
    },
    create() {
      // Targets without roles create links without one.
      const roleUid = this.hasRoles ? this.defaultRoleUid : null
      this.confirmIfAdmin(roleUid, async () => {
        this.creating = true
        this.hideError()
        try {
          const invitationLink = await this.targetType.createInvitationLink(
            this.workspace,
            this.target,
            roleUid
          )
          this.invitationLinks.push(invitationLink)
          // A new link has no name yet, so it's asked for right away.
          await this.$nextTick()
          this.nameRefs[invitationLink.id]?.focus()
        } catch (error) {
          this.handleError(error)
        }
        this.creating = false
      })
    },
    updateRole(invitationLink, roleUid) {
      if (roleUid === invitationLink.permissions) {
        return
      }
      this.confirmIfAdmin(roleUid, async () => {
        this.hideError()
        try {
          const updated = await this.targetType.updateInvitationLink(
            this.workspace,
            this.target,
            invitationLink,
            { permissions: roleUid }
          )
          Object.assign(invitationLink, updated)
        } catch (error) {
          this.handleError(error)
        }
      })
    },
    async updateName(invitationLink, value) {
      const name = value.trim()
      if (name === invitationLink.name) {
        return
      }
      this.hideError()
      try {
        const updated = await this.targetType.updateInvitationLink(
          this.workspace,
          this.target,
          invitationLink,
          { name }
        )
        Object.assign(invitationLink, updated)
      } catch (error) {
        this.handleError(error)
      }
    },
    removed(invitationLink) {
      this.invitationLinks = this.invitationLinks.filter(
        (link) => link.id !== invitationLink.id
      )
    },
  },
}
</script>
