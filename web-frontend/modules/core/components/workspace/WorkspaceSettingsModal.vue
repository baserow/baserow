<template>
  <Modal
    ref="modal"
    class="workspace-settings-modal"
    :left-sidebar="true"
    :left-sidebar-scrollable="true"
    :content-scrollable="true"
  >
    <template #sidebar>
      <div class="modal-sidebar__title">
        {{ $t('workspaceSettingsModal.title') }}
      </div>
      <ul class="modal-sidebar__nav">
        <li v-for="setting in registeredSettings" :key="setting.type">
          <a
            class="modal-sidebar__nav-link"
            :class="{ active: page === setting.type }"
            @click="setPage(setting.type)"
          >
            <i class="modal-sidebar__nav-icon" :class="setting.iconClass"></i>
            {{ setting.getName() }}
          </a>
        </li>
      </ul>
    </template>
    <template #content>
      <div v-if="loading" class="loading-absolute-center"></div>
      <div v-else-if="!settingPageComponent" class="placeholder">
        <div class="placeholder__icon">
          <i class="iconoir-settings"></i>
        </div>
        <h2 class="placeholder__header">
          {{ $t('workspaceSettingsModal.emptyTitle') }}
        </h2>
        <p class="placeholder__content">
          {{ $t('workspaceSettingsModal.emptyMessage') }}
        </p>
      </div>
      <component
        :is="settingPageComponent"
        v-else
        :workspace="workspace"
      ></component>
    </template>
  </Modal>
</template>

<script>
import modal from '@baserow/modules/core/mixins/modal'
import { notifyIf } from '@baserow/modules/core/utils/error'
import { getEnabledWorkspaceSettings } from '@baserow/modules/core/workspaceSettingsTypes'

export default {
  name: 'WorkspaceSettingsModal',
  mixins: [modal],
  props: {
    workspace: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      // The page asked for through `show(page)` or clicked in the sidebar. It's
      // only shown when it's available; `null` shows the first available page.
      selectedPage: null,
      loading: false,
    }
  },
  computed: {
    registeredSettings() {
      return getEnabledWorkspaceSettings(
        this.$registry,
        this.workspace,
        this.$hasPermission(
          'workspace.update',
          this.workspace,
          this.workspace.id
        )
      )
    },
    /**
     * The pages available can change after the modal is opened, for example when
     * the permissions of the workspace are loaded, so the shown page is derived
     * from them instead of being picked once.
     */
    activeSetting() {
      return (
        this.registeredSettings.find(
          (setting) => setting.type === this.selectedPage
        ) ?? this.registeredSettings[0]
      )
    },
    page() {
      return this.activeSetting?.type
    },
    settingPageComponent() {
      return this.activeSetting?.getComponent()
    },
  },
  created() {
    // Only the last call of `fetchRolesAndPermissions` is acted on.
    this.lastRequest = 0
  },
  methods: {
    setPage(page) {
      this.selectedPage = page
    },
    isPage(page) {
      return this.page === page
    },
    show(page = null, ...args) {
      this.setPage(page)
      this.fetchRolesAndPermissions()
      return modal.methods.show.call(this, ...args)
    },
    /**
     * Some pages are only there for people who can use them, which the
     * permissions of the workspace tell. They aren't loaded yet when the modal is
     * opened outside the workspace, like from the list of all workspaces.
     *
     * The modal can be closed and opened again while this is pending, which
     * starts it again. Only the last one decides what the modal does, so one of
     * an earlier opening that fails can't close the reopened modal.
     */
    async fetchRolesAndPermissions() {
      const request = ++this.lastRequest
      this.loading = true
      try {
        await this.$store.dispatch('workspace/fetchPermissions', this.workspace)
        await this.$store.dispatch('workspace/fetchRoles', this.workspace)
      } catch (error) {
        if (request !== this.lastRequest) {
          return
        }
        // Without the permissions it can't be known which pages are available,
        // so the modal is closed instead of saying there are none.
        this.hide()
        notifyIf(error, 'workspace')
      } finally {
        if (request === this.lastRequest) {
          this.loading = false
        }
      }
    },
  },
}
</script>
