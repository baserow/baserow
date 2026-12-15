<template>
  <div>
    <h2 class="box__title">{{ $t('mcpEndpointSettings.title') }}</h2>
    <Error :error="error"></Error>
    <!-- Key based endpoints can no longer be created. The tab only shows for users
    that still have some, so they can find, copy or delete them. -->
    <Tabs
      v-if="hasEndpoints"
      class="mcp-endpoint-settings__tabs"
      header-no-padding
      :tab-items="[
        { title: $t('mcpEndpointSettings.oauthTab') },
        { title: $t('mcpEndpointSettings.endpointTab') },
      ]"
      :selected-index="selectedTabIndex"
      @update:selected-index="selectedTabIndex = $event"
    ></Tabs>
    <!-- v-show keeps the connections loaded while the other tab is open. -->
    <McpOAuthConnections
      v-show="showOAuth"
      :key="oauthAttempt"
      @loaded="connectionsLoaded"
    />
    <div v-if="showOAuth && !oauthLoaded" class="loading"></div>
    <Alert
      v-if="showOAuth && oauthFailed"
      type="error"
      data-test="mcp-oauth-load-failed"
    >
      <template #title>{{
        $t('mcpEndpointSettings.oauthLoadFailedTitle')
      }}</template>
      {{ $t('mcpEndpointSettings.oauthLoadFailedMessage') }}
      <template #actions>
        <button class="alert__actions-button-text" @click="retryOAuth">
          {{ $t('mcpEndpointSettings.retry') }}
        </button>
      </template>
    </Alert>
    <div
      v-if="hasEndpoints"
      v-show="showEndpoints"
      data-test="mcp-endpoint-list"
    >
      <Alert
        type="warning"
        class="margin-bottom-2"
        data-test="mcp-endpoint-deprecated"
      >
        <template #title>{{
          $t('mcpEndpointSettings.deprecatedTitle')
        }}</template>
        {{ $t('mcpEndpointSettings.deprecatedMessage') }}
      </Alert>
      <McpEndpoint
        v-for="endpoint in endpoints"
        :key="endpoint.id"
        :endpoint="endpoint"
        @deleted="deleteEndpoint(endpoint.id)"
      ></McpEndpoint>
    </div>
  </div>
</template>

<script>
import error from '@baserow/modules/core/mixins/error'
import McpEndpoint from '@baserow/modules/core/components/settings/McpEndpoint'
import McpEndpointService from '@baserow/modules/core/services/mcpEndpoint'
import McpOAuthConnections from '@baserow/modules/core/components/settings/McpOAuthConnections'

export default {
  name: 'McpEndpointSettings',
  components: { McpEndpoint, McpOAuthConnections },
  mixins: [error],
  data() {
    return {
      oauthLoaded: false,
      oauthFailed: false,
      oauthAttempt: 0,
      selectedTabIndex: 0,
      endpoints: [],
    }
  },
  computed: {
    hasEndpoints() {
      return this.endpoints.length > 0
    },
    showEndpoints() {
      return this.hasEndpoints && this.selectedTabIndex === 1
    },
    showOAuth() {
      return !this.showEndpoints
    },
  },
  /**
   * Fetches the user's existing key based endpoints. They still work, but new ones
   * can't be created anymore. Endpoints in a workspace the user has left are
   * skipped: they no longer work and the backend refuses to delete them.
   */
  async mounted() {
    try {
      const { data } = await McpEndpointService(this.$client).fetchAll()
      this.endpoints = data.filter((endpoint) =>
        this.$store.getters['workspace/get'](endpoint.workspace_id)
      )
    } catch (error) {
      this.handleError(error, 'endpoint')
    }
  },
  methods: {
    /**
     * Opens the endpoints tab when the OAuth connections failed to load and the
     * user has endpoints, so the page still shows something useful.
     */
    connectionsLoaded(success) {
      this.oauthLoaded = true
      this.oauthFailed = !success
      if (!success) {
        this.selectedTabIndex = 1
      }
    },
    /**
     * Mounts the OAuth connections again, which fetches them again.
     */
    retryOAuth() {
      this.oauthLoaded = false
      this.oauthFailed = false
      this.oauthAttempt++
    },
    /**
     * Called when a endpoint is already deleted. It must then be removed from the
     * list of endpoints.
     */
    deleteEndpoint(endpointId) {
      const index = this.endpoints.findIndex(
        (endpoint) => endpoint.id === endpointId
      )
      this.endpoints.splice(index, 1)
      if (!this.hasEndpoints) {
        this.selectedTabIndex = 0
      }
    },
  },
}
</script>
