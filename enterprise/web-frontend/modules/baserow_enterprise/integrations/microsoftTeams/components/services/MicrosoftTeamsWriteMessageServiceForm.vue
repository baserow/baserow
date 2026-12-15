<template>
  <form @submit.prevent>
    <Alert v-if="!values.integration_id" type="info-neutral">
      <p>{{ $t('microsoftTeamsForm.alertMessage') }}</p>
    </Alert>
    <FormGroup
      :label="$t('microsoftTeamsForm.integrationLabel')"
      small-label
      required
      class="margin-bottom-2"
    >
      <IntegrationDropdown
        :model-value="values.integration_id"
        :application="application"
        :integrations="integrations"
        :integration-type="integrationType"
        :service-types="[serviceType.getType()]"
        @update:model-value="selectIntegration"
      />
      <template v-if="integration?.account_email" #helper>
        {{
          $t('microsoftTeamsForm.sentAs', {
            name: integration.account_name || integration.account_email,
            email: integration.account_email,
          })
        }}
      </template>
    </FormGroup>

    <template v-if="integration">
      <Alert v-if="isPersonalAccount" type="error">
        <p>{{ $t('microsoftTeamsForm.personalAccount') }}</p>
      </Alert>
      <Alert v-else-if="needsAccess" type="warning">
        <template #title>{{
          integration.connected
            ? $t('microsoftTeamsForm.grantAccessTitle')
            : $t('microsoftTeamsForm.reconnectTitle')
        }}</template>
        <p>
          {{
            integration.connected
              ? $t('microsoftTeamsForm.grantAccessDescription')
              : $t('microsoftTeamsForm.reconnectDescription')
          }}
        </p>
        <template #actions>
          <Button
            type="secondary"
            :loading="signingIn"
            :disabled="signingIn"
            @click.prevent="grantAccess"
          >
            {{
              integration.connected
                ? $t('microsoftTeamsForm.grantAccess')
                : $t('microsoftTeamsForm.reconnect')
            }}
          </Button>
          <ButtonText v-if="signingIn" @click.prevent="cancelSignIn">
            {{ $t('action.cancel') }}
          </ButtonText>
        </template>
      </Alert>
      <Alert v-if="signInError" type="error">
        <p>{{ signInError }}</p>
      </Alert>
    </template>

    <FormGroup
      :label="$t('microsoftTeamsForm.destinationLabel')"
      small-label
      required
      class="margin-bottom-2"
    >
      <SegmentControl
        :segments="destinationSegments"
        :active-index="destinationIndex"
        size="small"
        @update:active-index="selectDestinationType"
      />
    </FormGroup>

    <template v-if="values.destination_type === DESTINATION_TYPE.CHANNEL">
      <FormGroup
        :label="$t('microsoftTeamsForm.teamLabel')"
        small-label
        required
        class="margin-bottom-2"
        :class="{ 'microsoft-teams-destination': pickersAvailable }"
        :error-message="teams.error"
      >
        <InjectedFormulaInput
          :model-value="values.team_id"
          allow-raw-values
          :placeholder="$t('microsoftTeamsForm.teamIdPlaceholder')"
          @update:model-value="updateDestination('team_id', $event)"
        >
          <template #raw-input="{ value, input, disabled, readOnly }">
            <Dropdown
              v-if="canPick('team_id')"
              :value="value"
              :disabled="disabled || readOnly"
              :loading="teams.loading"
              :placeholder="$t('microsoftTeamsForm.teamPlaceholder')"
              show-search
              @input="pickTeam($event, input)"
            >
              <DropdownItem
                v-for="item in teamItems"
                :key="item.id"
                :name="item.name || $t('microsoftTeamsForm.unknownItem')"
                :value="item.id"
              />
            </Dropdown>
            <FormInput
              v-else
              :model-value="value"
              :disabled="disabled || readOnly"
              :placeholder="$t('microsoftTeamsForm.teamIdPlaceholder')"
              @update:model-value="input"
            />
          </template>
          <template
            v-if="pickersAvailable"
            #mode-toggle="{ mode, toggle, disabled }"
          >
            <ButtonText
              size="small"
              button-type="button"
              :disabled="disabled"
              @click="toggleDestination('team_id', toggle)"
            >
              {{
                mode === 'raw'
                  ? $t('microsoftTeamsForm.useFormula')
                  : canPick('team_id')
                    ? $t('microsoftTeamsForm.pickFromList')
                    : $t('microsoftTeamsForm.useId')
              }}
            </ButtonText>
          </template>
        </InjectedFormulaInput>
      </FormGroup>

      <FormGroup
        :label="$t('microsoftTeamsForm.channelLabel')"
        small-label
        required
        class="margin-bottom-2"
        :class="{ 'microsoft-teams-destination': pickersAvailable }"
        :error-message="channels.error"
        :helper-text="
          pickersAvailable && hasDynamicTeam && !isFormula('channel_id')
            ? $t('microsoftTeamsForm.dynamicTeamChannelHelp')
            : ''
        "
      >
        <InjectedFormulaInput
          :model-value="values.channel_id"
          allow-raw-values
          :placeholder="$t('microsoftTeamsForm.channelIdPlaceholder')"
          @update:model-value="updateDestination('channel_id', $event)"
        >
          <template #raw-input="{ value, input, disabled, readOnly }">
            <Dropdown
              v-if="pickersAvailable && !hasDynamicTeam"
              :value="pickedTeamId ? value : null"
              :disabled="disabled || readOnly || !pickedTeamId"
              :loading="channels.loading"
              :placeholder="
                $t(
                  pickedTeamId
                    ? 'microsoftTeamsForm.channelPlaceholder'
                    : 'microsoftTeamsForm.chooseTeamFirst'
                )
              "
              show-search
              @input="pickChannel($event, input)"
            >
              <DropdownItem
                v-for="item in channelItems"
                :key="item.id"
                :name="item.name || $t('microsoftTeamsForm.unknownItem')"
                :value="item.id"
              />
            </Dropdown>
            <FormInput
              v-else
              :model-value="value"
              :disabled="disabled || readOnly"
              :placeholder="$t('microsoftTeamsForm.channelIdPlaceholder')"
              @update:model-value="input"
            />
          </template>
          <template
            v-if="pickersAvailable"
            #mode-toggle="{ mode, toggle, disabled }"
          >
            <ButtonText
              size="small"
              button-type="button"
              :disabled="disabled"
              @click="toggleDestination('channel_id', toggle)"
            >
              {{
                mode === 'raw'
                  ? $t('microsoftTeamsForm.useFormula')
                  : hasDynamicTeam
                    ? $t('microsoftTeamsForm.useId')
                    : $t('microsoftTeamsForm.pickFromList')
              }}
            </ButtonText>
          </template>
        </InjectedFormulaInput>
      </FormGroup>
    </template>

    <FormGroup
      v-else
      :label="$t('microsoftTeamsForm.chatLabel')"
      small-label
      required
      class="margin-bottom-2"
      :class="{ 'microsoft-teams-destination': pickersAvailable }"
      :error-message="chats.error"
    >
      <InjectedFormulaInput
        :model-value="values.chat_id"
        allow-raw-values
        :placeholder="$t('microsoftTeamsForm.chatIdPlaceholder')"
        @update:model-value="updateDestination('chat_id', $event)"
      >
        <template #raw-input="{ value, input, disabled, readOnly }">
          <Dropdown
            v-if="canPick('chat_id')"
            :value="value"
            :disabled="disabled || readOnly"
            :loading="chats.loading"
            :placeholder="$t('microsoftTeamsForm.chatPlaceholder')"
            show-search
            @input="pickChat($event, input)"
          >
            <DropdownItem
              v-for="item in chatItems"
              :key="item.id"
              :name="item.name || $t('microsoftTeamsForm.unnamedChat')"
              :value="item.id"
            />
          </Dropdown>
          <FormInput
            v-else
            :model-value="value"
            :disabled="disabled || readOnly"
            :placeholder="$t('microsoftTeamsForm.chatIdPlaceholder')"
            @update:model-value="input"
          />
        </template>
        <template
          v-if="pickersAvailable"
          #mode-toggle="{ mode, toggle, disabled }"
        >
          <ButtonText
            size="small"
            button-type="button"
            :disabled="disabled"
            @click="toggleDestination('chat_id', toggle)"
          >
            {{
              mode === 'raw'
                ? $t('microsoftTeamsForm.useFormula')
                : canPick('chat_id')
                  ? $t('microsoftTeamsForm.pickFromList')
                  : $t('microsoftTeamsForm.useId')
            }}
          </ButtonText>
        </template>
      </InjectedFormulaInput>
    </FormGroup>

    <FormGroup
      :label="$t('microsoftTeamsForm.messageLabel')"
      small-label
      required
      class="margin-bottom-2"
    >
      <InjectedFormulaInput
        v-model="values.message"
        :placeholder="$t('microsoftTeamsForm.messagePlaceholder')"
        textarea
      />
    </FormGroup>
  </form>
</template>

<script>
import form from '@baserow/modules/core/mixins/form'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput.vue'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown.vue'
import { MicrosoftIntegrationType } from '@baserow/modules/integrations/microsoft/integrationTypes'
import {
  OAuthSignInError,
  openOAuthSignInPopup,
  useOAuthSignIn,
} from '@baserow/modules/integrations/oauthAccount/composables/useOAuthSignIn'
import { OAUTH_ERROR_CODE } from '@baserow/modules/integrations/oauthAccount/constants'
import { oauthErrorMessage } from '@baserow/modules/integrations/oauthAccount/utils'
import MicrosoftTeamsService from '@baserow_enterprise/integrations/microsoftTeams/services/microsoftTeams'
import {
  DESTINATION_TYPE,
  formulaForId,
  isFormulaEmpty,
  literalFromFormula,
  watchRemoteList,
} from '@baserow_enterprise/integrations/microsoftTeams/utils'

/**
 * Sends a Teams message as the account of a Microsoft integration. The team,
 * channel or chat is picked from the account's own, or given as an id or a
 * formula for a destination that depends on data.
 */
export default {
  name: 'MicrosoftTeamsWriteMessageServiceForm',
  components: { IntegrationDropdown, InjectedFormulaInput },
  mixins: [form],
  props: {
    application: {
      type: Object,
      required: true,
    },
  },
  setup() {
    return { oauth: useOAuthSignIn(MicrosoftIntegrationType.getType()) }
  },
  data() {
    return {
      DESTINATION_TYPE,
      allowedValues: [
        'integration_id',
        'destination_type',
        'team_id',
        'channel_id',
        'chat_id',
        'destination_label',
        'message',
      ],
      values: {
        integration_id: null,
        destination_type: DESTINATION_TYPE.CHANNEL,
        team_id: formulaForId(''),
        channel_id: formulaForId(''),
        chat_id: formulaForId(''),
        destination_label: '',
        message: { formula: '', mode: 'simple' },
      },
      // The lists to pick from, see `created`.
      teams: null,
      channels: null,
      chats: null,
      signingIn: false,
      signInError: '',
      abortController: null,
    }
  },
  computed: {
    serviceType() {
      return this.$registry.get('service', 'microsoft_teams_write_message')
    },
    integrationType() {
      return this.serviceType.integrationType
    },
    integrations() {
      return this.$store.getters['integration/getIntegrations'](
        this.application
      ).filter(({ type }) => type === this.integrationType.type)
    },
    integration() {
      return (
        this.integrations.find(({ id }) => id === this.values.integration_id) ||
        null
      )
    },
    isPersonalAccount() {
      return this.integration?.account_type === 'personal'
    },
    needsAccess() {
      if (!this.integration) return false
      if (!this.integration.connected) return true
      // The integration as the store holds it, current once access is
      // granted, against what the service needs.
      return (
        this.integrationType.getMissingScopes(
          this.integration,
          this.defaultValues
        ).length > 0
      )
    },
    /** Whether the account can list its teams, channels and chats. */
    pickersAvailable() {
      return Boolean(
        this.integration && !this.isPersonalAccount && !this.needsAccess
      )
    },
    destinationSegments() {
      return [
        {
          value: DESTINATION_TYPE.CHANNEL,
          label: this.$t('microsoftTeamsForm.channel'),
        },
        {
          value: DESTINATION_TYPE.CHAT,
          label: this.$t('microsoftTeamsForm.chat'),
        },
      ]
    },
    destinationIndex() {
      return this.destinationSegments.findIndex(
        ({ value }) => value === this.values.destination_type
      )
    },
    pickedTeamId() {
      return this.pickersAvailable
        ? literalFromFormula(this.values.team_id)
        : null
    },
    /** A runtime team formula cannot supply a channel list while editing. */
    hasDynamicTeam() {
      return (
        !isFormulaEmpty(this.values.team_id) &&
        literalFromFormula(this.values.team_id) === null
      )
    },
    teamItems() {
      return this.withCurrent(this.teams.items, 'team_id')
    },
    channelItems() {
      return this.withCurrent(this.channels.items, 'channel_id')
    },
    chatItems() {
      return this.withCurrent(this.chats.items, 'chat_id')
    },
    isChannel() {
      return this.values.destination_type === DESTINATION_TYPE.CHANNEL
    },
  },
  created() {
    // Older pickers stored IDs as simple string literals. Preserve their value
    // while showing them in the shared raw input. Subsequent mode changes are
    // stored on the formula itself, including an empty formula-mode field.
    for (const field of ['team_id', 'channel_id', 'chat_id']) {
      const value = this.values[field]
      const id = literalFromFormula(value)
      if (
        value?.mode !== 'advanced' &&
        (isFormulaEmpty(value) || id !== null)
      ) {
        this.values[field] = { ...value, ...formulaForId(id) }
      }
    }
    // Each list loads for what it needs, and again when that changes: an
    // account, a team, or a field switched back from a formula to its list.
    const service = MicrosoftTeamsService(this.$client)
    const loadFailed = () => this.$t('microsoftTeamsForm.loadFailed')
    this.teams = watchRemoteList(
      this,
      () =>
        this.isChannel && this.pickable('team_id')
          ? { integrationId: this.values.integration_id }
          : null,
      ({ integrationId }, signal) =>
        service.listTeams(integrationId, { signal }),
      loadFailed
    )
    this.channels = watchRemoteList(
      this,
      () =>
        this.isChannel && this.pickedTeamId && this.pickable('channel_id')
          ? {
              integrationId: this.values.integration_id,
              teamId: this.pickedTeamId,
            }
          : null,
      ({ integrationId, teamId }, signal) =>
        service.listChannels(integrationId, teamId, { signal }),
      loadFailed
    )
    this.chats = watchRemoteList(
      this,
      () =>
        !this.isChannel && this.pickable('chat_id')
          ? { integrationId: this.values.integration_id }
          : null,
      ({ integrationId }, signal) =>
        service.listChats(integrationId, { signal }),
      loadFailed
    )
  },
  beforeUnmount() {
    this.abortController?.abort()
  },
  methods: {
    literalFromFormula,
    /** Whether the field is using the formula editor rather than a raw ID. */
    isFormula(field) {
      return this.values[field]?.mode !== 'raw'
    },
    canPick(field) {
      return (
        this.pickersAvailable &&
        (field !== 'channel_id' || Boolean(this.pickedTeamId))
      )
    },
    pickable(field) {
      return this.canPick(field) && !this.isFormula(field)
    },
    /** Keep fixed IDs when only their input mode changes. */
    toggleDestination(field, toggle) {
      const value = this.values[field]
      const id = literalFromFormula(value)
      if (value.mode !== 'raw' && id !== null) {
        this.updateDestination(field, { ...value, ...formulaForId(id) })
      } else {
        toggle()
      }
    },
    /** Preserve labels for mode changes; invalidate a channel for a new team ID. */
    updateDestination(field, value) {
      const previousId = literalFromFormula(this.values[field])
      const nextId = literalFromFormula(value)
      this.values[field] = value
      if (previousId !== nextId) {
        this.values.destination_label = ''
        if (field === 'team_id' && previousId && nextId) {
          this.clearChannel()
        }
      }
    },
    clearChannel() {
      this.values.channel_id = { ...this.values.channel_id, formula: '' }
      this.values.destination_label = ''
    },
    /**
     * The loaded items, plus the picked one when it isn't among them, e.g.
     * while they load, named by the label the action keeps.
     */
    withCurrent(items, field) {
      const id = literalFromFormula(this.values[field])
      if (!id || items.some((item) => item.id === id)) {
        return items
      }
      const name =
        (field !== 'team_id' && this.values.destination_label) ||
        this.$t('microsoftTeamsForm.unknownItem')
      return [{ id, name }, ...items]
    },
    /**
     * Chosen by the person, unlike a value an undo restores. What was picked
     * from another account's lists may not be reachable from this one, so it's
     * cleared. Formulas don't depend on an account, and values entered before
     * any account was chosen are kept.
     */
    selectIntegration(integrationId) {
      const previousId = this.values.integration_id
      this.values.integration_id = integrationId
      this.signInError = ''
      if (previousId === null || previousId === integrationId) {
        return
      }
      for (const field of ['team_id', 'channel_id', 'chat_id']) {
        if (!this.isFormula(field)) {
          this.values[field] = formulaForId('')
        }
      }
      this.values.destination_label = ''
    },
    selectDestinationType(index) {
      const type = this.destinationSegments[index].value
      if (type !== this.values.destination_type) {
        this.values.destination_type = type
        this.values.destination_label = ''
      }
    },
    pickTeam(teamId, input) {
      if (teamId === literalFromFormula(this.values.team_id)) return
      input(teamId)
      // The channel belongs to the team.
      this.clearChannel()
    },
    pickChannel(channelId, input) {
      const channel = this.channels.items.find(({ id }) => id === channelId)
      const team = this.teams.items.find(({ id }) => id === this.pickedTeamId)
      input(channelId)
      this.values.destination_label = [channel?.name, team?.name]
        .filter(Boolean)
        .join(' · ')
    },
    pickChat(chatId, input) {
      const chat = this.chats.items.find(({ id }) => id === chatId)
      input(chatId)
      this.values.destination_label = chat?.name || ''
    },
    async grantAccess() {
      // Opened straight from the click, before any request, or it's blocked.
      const popup = openOAuthSignInPopup(this.integrationType.getType())
      this.signingIn = true
      this.signInError = ''
      this.abortController = new AbortController()
      try {
        await this.oauth.signIn({
          popup,
          application: this.application,
          integration: this.integration,
          serviceTypes: [this.serviceType.getType()],
          signal: this.abortController.signal,
        })
      } catch (error) {
        let code = null
        if (error instanceof OAuthSignInError) {
          code = error.code
        } else if (error.handler) {
          error.handler.handled()
          code = error.handler.code
        } else {
          throw error
        }
        if (code !== OAUTH_ERROR_CODE.SIGN_IN_CANCELLED) {
          this.signInError = oauthErrorMessage(
            this.$t,
            code,
            this.integrationType.providerName
          )
        }
      } finally {
        this.signingIn = false
        this.abortController = null
      }
    },
    cancelSignIn() {
      // The popup may be cut off from this page, so its closing can't be
      // waited for: the person gives up here instead.
      this.abortController?.abort()
    },
  },
}
</script>
