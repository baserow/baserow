<template>
  <Dropdown
    ref="dropdown"
    :value="currentValue"
    fixed-items
    class="integration-dropdown"
    :size="size"
    :disabled="disabled || !integrationType"
    :placeholder="
      !integrationType
        ? $t('integrationDropdown.selectTypeFirst')
        : placeholder || $t('integrationDropdown.integrationPlaceholder')
    "
    :show-footer="!workspaceIntegrations.length"
    @input="select($event)"
  >
    <DropdownItem v-if="noneLabel" :name="noneLabel" :value="null" />
    <!--
      Named after the application, as the dropdown is used in every kind of
      application and they're called differently. Without workspace
      integrations there's nothing to tell apart, so it has no title.
    -->
    <DropdownSection
      :title="workspaceIntegrations.length ? application.name : null"
    >
      <DropdownItem
        v-for="integrationItem in applicationIntegrations"
        :key="integrationItem.id"
        :name="
          integrationItem.can_associate === false
            ? $t('integrationDropdown.restricted')
            : integrationItem.name
        "
        :value="integrationItem.id"
        :disabled="
          !integrationItem.can_associate && integrationItem.id !== currentValue
        "
        :image="integrationType?.image"
      >
        <template
          v-if="
            allowEditing &&
            integrationItem.can_associate &&
            integrationItem.can_edit !== false
          "
          #options
        >
          <button
            v-tooltip="$t('integrationDropdown.editIntegration')"
            type="button"
            class="select__item-options integration-dropdown__action"
            :aria-label="$t('integrationDropdown.editIntegration')"
            @click="edit(integrationItem)"
          >
            <i class="iconoir-edit-pencil" aria-hidden="true"></i>
          </button>
        </template>
      </DropdownItem>
      <!--
        Adding belongs to this application's own integrations: the workspace
        ones are added from the workspace settings. It isn't an item, so a
        search doesn't filter it out, and the empty state offers it when
        nothing matches. Without workspace integrations the footer adds.
      -->
      <li
        v-if="workspaceIntegrations.length"
        class="select__item select__item--no-options visible"
      >
        <button
          type="button"
          class="select__item-link integration-dropdown__add"
          @click="add"
        >
          <span class="select__item-name">
            <i class="select__item-icon iconoir-plus" aria-hidden="true"></i>
            {{ $t('integrationDropdown.addIntegration') }}
          </span>
        </button>
      </li>
    </DropdownSection>
    <DropdownSection
      v-if="workspaceIntegrations.length"
      :title="$t('integrationDropdown.workspaceIntegrations')"
    >
      <DropdownItem
        v-for="integrationItem in workspaceIntegrations"
        :key="integrationItem.id"
        :name="
          integrationItem.can_associate === false
            ? $t('integrationDropdown.restricted')
            : integrationItem.name
        "
        :value="integrationItem.id"
        :image="integrationType?.image"
        :disabled="
          !integrationItem.can_associate && integrationItem.id !== currentValue
        "
        :description="
          integrationItem.can_associate === false
            ? null
            : integrationType?.getWorkspaceHint(integrationItem)
        "
      >
        <template
          v-if="
            allowEditing &&
            canOpenWorkspaceSettings &&
            integrationItem.can_associate
          "
          #options
        >
          <button
            v-tooltip="$t('integrationDropdown.editInWorkspaceSettings')"
            type="button"
            class="select__item-options integration-dropdown__action"
            :aria-label="$t('integrationDropdown.editInWorkspaceSettings')"
            @click="openWorkspaceSettings"
          >
            <i class="iconoir-arrow-up-right" aria-hidden="true"></i>
          </button>
        </template>
      </DropdownItem>
    </DropdownSection>
    <IntegrationCreateEditModal
      v-if="integrationType"
      ref="IntegrationCreateEditModal"
      :application="application"
      :integration-type="integrationType"
      :service-types="serviceTypes"
      create
      @created="select($event.id)"
    />
    <IntegrationCreateEditModal
      v-if="editedIntegration"
      ref="IntegrationEditModal"
      :application="application"
      :integration="editedIntegration"
      :service-types="serviceTypes"
    />
    <WorkspaceSettingsModal
      v-if="allowEditing && canOpenWorkspaceSettings"
      ref="workspaceSettings"
      :workspace="workspace"
    />
    <template #emptyState>
      <!-- "No authentication" isn't an integration, so it isn't named here. -->
      {{
        noneLabel
          ? $t('dropdown.empty')
          : $t('integrationDropdown.noIntegrations')
      }}
      <!--
        Only a search empties the list once there are sections, and there's no
        footer then: adding stays at hand whatever the message.
      -->
      <button
        v-if="workspaceIntegrations.length"
        type="button"
        class="select__footer-button integration-dropdown__empty-add"
        @click="add"
      >
        <i class="iconoir-plus"></i>
        {{ $t('integrationDropdown.addIntegration') }}
      </button>
    </template>
    <template #footer>
      <button type="button" class="select__footer-button" @click="add">
        <i class="iconoir-plus"></i>
        {{ $t('integrationDropdown.addIntegration') }}
      </button>
    </template>
  </Dropdown>
</template>

<script>
import { getDefaultIntegration } from '@baserow/modules/core/utils/integration'
import { trapFocus } from '@baserow/modules/core/utils/dom'
import IntegrationCreateEditModal from '@baserow/modules/core/components/integrations/IntegrationCreateEditModal'
import DropdownSection from '@baserow/modules/core/components/DropdownSection'
import WorkspaceSettingsModal from '@baserow/modules/core/components/workspace/WorkspaceSettingsModal'

export default {
  name: 'IntegrationDropdown',
  components: {
    IntegrationCreateEditModal,
    DropdownSection,
    WorkspaceSettingsModal,
  },
  props: {
    value: {
      type: Number,
      required: false,
      default: null,
    },
    /**
     * What a `v-model` parent binds. Declared rather than read out of
     * `$attrs`, so this component passes one resolved value down instead of
     * relying on the attribute also falling through to the dropdown below.
     */
    modelValue: {
      type: Number,
      required: false,
      default: undefined,
    },
    application: {
      type: Object,
      required: true,
    },
    integrationType: {
      type: Object,
      required: false,
      default: null,
    },
    /**
     * The integrations that can be chosen, usually what the
     * `integration/getUsableIntegrations` getter returns: the application's own
     * and the workspace ones, which are listed apart.
     */
    integrations: {
      type: Array,
      required: true,
    },
    disabled: {
      type: Boolean,
      required: false,
      default: false,
    },
    size: {
      type: String,
      required: false,
      default: 'regular',
    },
    placeholder: {
      type: String,
      required: false,
      default: null,
    },
    /**
     * Whether the integrations can be edited from here: the application's own
     * open their edit modal, the workspace ones link to the workspace
     * settings. A host that is only being looked at turns it off.
     */
    allowEditing: {
      type: Boolean,
      required: false,
      default: true,
    },
    /**
     * Select an unambiguous default, preferring the application's own
     * integrations. Callers opt in for creation forms.
     */
    autoSelectFirst: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * For a service whose integration is optional: the name of a first choice
     * that clears it, like "No authentication".
     */
    noneLabel: {
      type: String,
      required: false,
      default: null,
    },
    /**
     * The service types the integration is picked for. An integration that
     * connects an account by signing in asks for what they need.
     */
    serviceTypes: {
      type: Array,
      required: false,
      default: () => [],
    },
  },
  emits: ['input', 'update:modelValue'],
  data() {
    return {
      editedIntegrationId: null,
    }
  },
  computed: {
    /**
     * Keep a restricted selection visible even if the API omits it from the
     * list.
     */
    selectableIntegrations() {
      const available = this.integrations.filter(
        (item) => item.can_associate || item.id === this.currentValue
      )
      if (
        this.currentValue &&
        !available.some(({ id }) => id === this.currentValue)
      ) {
        return [...available, { id: this.currentValue, can_associate: false }]
      }
      return available
    },

    /**
     * What the parent has selected, whichever way it bound it: `v-model`
     * sends `modelValue`, older callers send `value`.
     */
    currentValue() {
      return this.modelValue === undefined ? this.value : this.modelValue
    },
    /**
     * The integrations of another application, which can only be the shared
     * application of the workspace.
     */
    workspaceIntegrations() {
      return this.selectableIntegrations.filter(
        ({ application_id: applicationId }) =>
          applicationId !== this.application.id
      )
    },
    applicationIntegrations() {
      return this.selectableIntegrations.filter(
        ({ application_id: applicationId }) =>
          applicationId === this.application.id
      )
    },
    /**
     * The integration whose edit modal is open, looked up again so the modal
     * shows its latest values.
     */
    editedIntegration() {
      return (
        this.applicationIntegrations.find(
          ({ id, can_associate, can_edit }) =>
            id === this.editedIntegrationId &&
            can_associate &&
            can_edit !== false
        ) || null
      )
    },
    workspace() {
      const workspaceId = this.application.workspace?.id
      return workspaceId
        ? this.$store.getters['workspace/get'](workspaceId)
        : null
    },
    /**
     * A workspace integration is changed for every application at once, from
     * the Integrations page of the workspace settings.
     */
    canOpenWorkspaceSettings() {
      return (
        !!this.workspace &&
        this.$hasPermission(
          'workspace.list_integrations',
          this.workspace,
          this.workspace.id
        )
      )
    },
  },
  watch: {
    integrations: {
      handler(newValue) {
        if (this.autoSelectFirst && this.currentValue === null) {
          const integration = getDefaultIntegration(newValue, this.application)
          if (integration) {
            this.$nextTick(() => {
              if (this.currentValue === null) {
                this.select(integration.id)
              }
            })
          }
        }
      },
      immediate: true,
    },
  },
  methods: {
    /**
     * Every way of choosing one goes through here. Declaring
     * `update:modelValue` keeps a parent's listener out of `$attrs`, so it no
     * longer falls through to the dropdown below and this is the only thing
     * that reaches a `v-model` parent. `input` is kept for anything still
     * bound the Vue 2 way.
     *
     * @param {Number|null} integrationId The integration that was chosen.
     */
    select(integrationId) {
      this.$emit('input', integrationId)
      this.$emit('update:modelValue', integrationId)
    },
    /**
     * Opens one of the modals from a button of the dropdown, which closes. The
     * focus was on that button: it moves into the modal and stays there, so
     * what's typed never reaches the form behind it.
     *
     * @param {Object} modal The modal component to open.
     * @param {...any} args What the modal's `show` takes.
     */
    async openModal(modal, ...args) {
      this.$refs.dropdown.hide()
      modal.show(...args)
      await this.$nextTick()
      const element = modal.getTeleportedElement()
      if (element) {
        trapFocus(element)
      }
    },
    add() {
      this.openModal(this.$refs.IntegrationCreateEditModal)
    },
    /**
     * Opens the edit modal of an integration without choosing it.
     *
     * @param {Object} integration The application integration to edit.
     */
    async edit(integration) {
      this.editedIntegrationId = integration.id
      await this.$nextTick()
      this.openModal(this.$refs.IntegrationEditModal)
    },
    openWorkspaceSettings() {
      this.openModal(this.$refs.workspaceSettings, 'integrations')
    },
  },
}
</script>
