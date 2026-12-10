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
        :error-message="teams.error"
      >
        <InjectedFormulaInput
          v-if="!pickable('team_id')"
          v-model="values.team_id"
          :placeholder="$t('microsoftTeamsForm.teamIdPlaceholder')"
        />
        <Dropdown
          v-else
          :value="literalFromFormula(values.team_id)"
          :loading="teams.loading"
          :placeholder="$t('microsoftTeamsForm.teamPlaceholder')"
          show-search
          @input="pickTeam"
        >
          <DropdownItem
            v-for="team in teamItems"
            :key="team.id"
            :name="team.name"
            :value="team.id"
          />
        </Dropdown>
        <!-- Always passed: FormGroup only checks its slots when mounted. -->
        <template #after-label>
          <ButtonText
            v-if="pickersAvailable"
            size="small"
            button-type="button"
            @click="toggleFormula('team_id')"
          >
            {{ switchLabel('team_id') }}
          </ButtonText>
        </template>
      </FormGroup>

      <FormGroup
        :label="$t('microsoftTeamsForm.channelLabel')"
        small-label
        required
        class="margin-bottom-2"
        :error-message="channels.error"
      >
        <InjectedFormulaInput
          v-if="!pickable('channel_id') || !pickedTeamId"
          v-model="values.channel_id"
          :placeholder="$t('microsoftTeamsForm.channelIdPlaceholder')"
        />
        <Dropdown
          v-else
          :value="literalFromFormula(values.channel_id)"
          :loading="channels.loading"
          :placeholder="$t('microsoftTeamsForm.channelPlaceholder')"
          show-search
          @input="pickChannel"
        >
          <DropdownItem
            v-for="channel in channelItems"
            :key="channel.id"
            :name="channel.name"
            :value="channel.id"
          />
        </Dropdown>
        <template #after-label>
          <ButtonText
            v-if="pickersAvailable && pickedTeamId"
            size="small"
            button-type="button"
            @click="toggleFormula('channel_id')"
          >
            {{ switchLabel('channel_id') }}
          </ButtonText>
        </template>
      </FormGroup>
    </template>

    <FormGroup
      v-else
      :label="$t('microsoftTeamsForm.chatLabel')"
      small-label
      required
      class="margin-bottom-2"
      :error-message="chats.error"
    >
      <InjectedFormulaInput
        v-if="!pickable('chat_id')"
        v-model="values.chat_id"
        :placeholder="$t('microsoftTeamsForm.chatIdPlaceholder')"
      />
      <Dropdown
        v-else
        :value="literalFromFormula(values.chat_id)"
        :loading="chats.loading"
        :placeholder="$t('microsoftTeamsForm.chatPlaceholder')"
        show-search
        @input="pickChat"
      >
        <DropdownItem
          v-for="chat in chatItems"
          :key="chat.id"
          :name="chat.name || $t('microsoftTeamsForm.unnamedChat')"
          :value="chat.id"
        />
      </Dropdown>
      <template #after-label>
        <ButtonText
          v-if="pickersAvailable"
          size="small"
          button-type="button"
          @click="toggleFormula('chat_id')"
        >
          {{ switchLabel('chat_id') }}
        </ButtonText>
      </template>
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
  formulaForLiteral,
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
        team_id: { formula: '', mode: 'simple' },
        channel_id: { formula: '', mode: 'simple' },
        chat_id: { formula: '', mode: 'simple' },
        destination_label: '',
        message: { formula: '', mode: 'simple' },
      },
      // How the person switched an id field: true for an id or a formula,
      // false for the list. Fields not switched follow their value.
      formulaToggles: {},
      // The lists to pick from, see `created`.
      teams: null,
      channels: null,
      chats: null,
      signingIn: false,
      signInError: '',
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
      return this.pickable('team_id')
        ? literalFromFormula(this.values.team_id)
        : null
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
  methods: {
    literalFromFormula,
    /**
     * Whether an id field shows as an id or formula input: always when its
     * value is more than a picked id, else as switched. Derived from the
     * value first, so a formula restored by undo, changed by someone else, or
     * typed before the lists were available is never hidden behind a list.
     */
    isFormula(field) {
      const formula = this.values[field]
      if (!isFormulaEmpty(formula) && literalFromFormula(formula) === null) {
        return true
      }
      return this.formulaToggles[field] === true
    },
    pickable(field) {
      return this.pickersAvailable && !this.isFormula(field)
    },
    switchLabel(field) {
      return this.isFormula(field)
        ? this.$t('microsoftTeamsForm.pickFromList')
        : this.$t('microsoftTeamsForm.useFormula')
    },
    toggleFormula(field) {
      const formula = !this.isFormula(field)
      this.formulaToggles = { ...this.formulaToggles, [field]: formula }
      // A label only names a picked destination.
      this.values.destination_label = ''
      if (!formula) {
        // Back to the list: an id typed meanwhile may not be in it.
        if (literalFromFormula(this.values[field]) === null) {
          this.values[field] = formulaForLiteral('')
        }
      }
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
          this.values[field] = formulaForLiteral('')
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
    pickTeam(teamId) {
      if (teamId === literalFromFormula(this.values.team_id)) return
      this.values.team_id = formulaForLiteral(teamId)
      // The channel belongs to the team.
      this.values.channel_id = formulaForLiteral('')
      this.values.destination_label = ''
    },
    pickChannel(channelId) {
      const channel = this.channels.items.find(({ id }) => id === channelId)
      const team = this.teams.items.find(({ id }) => id === this.pickedTeamId)
      this.values.channel_id = formulaForLiteral(channelId)
      this.values.destination_label = [channel?.name, team?.name]
        .filter(Boolean)
        .join(' · ')
    },
    pickChat(chatId) {
      const chat = this.chats.items.find(({ id }) => id === chatId)
      this.values.chat_id = formulaForLiteral(chatId)
      this.values.destination_label = chat?.name || ''
    },
    async grantAccess() {
      // Opened straight from the click, before any request, or it's blocked.
      const popup = openOAuthSignInPopup(this.integrationType.getType())
      this.signingIn = true
      this.signInError = ''
      try {
        await this.oauth.signIn({
          popup,
          application: this.application,
          integration: this.integration,
          serviceTypes: [this.serviceType.getType()],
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
      }
    },
  },
}
</script>
