<template>
  <div v-if="loaded" class="mcp-oauth-connections">
    <h3 class="mcp-oauth-connections__title">
      {{ $t('mcpOAuthConnections.title') }}
    </h3>
    <p class="mcp-oauth-connections__description">
      {{ $t('mcpOAuthConnections.description') }}
    </p>
    <div class="mcp-oauth-connections__url margin-bottom-1">
      <div class="mcp-oauth-connections__url-box" data-test="mcp-oauth-url">
        {{ mcpUrl }}
      </div>
      <a
        v-tooltip="$t('mcpOAuthConnections.copyURL')"
        class="mcp-oauth-connections__url-copy"
        @click="copyUrl"
      >
        <i class="iconoir-copy" />
        <Copied ref="copied"></Copied>
      </a>
    </div>
    <i18n-t
      scope="global"
      keypath="mcpOAuthConnections.setupSteps"
      tag="p"
      class="mcp-oauth-connections__description"
    >
      <template #link>
        <a
          :href="docsUrl"
          target="_blank"
          rel="noopener noreferrer"
          data-test="mcp-oauth-setup-docs"
          >{{ $t('mcpOAuthConnections.setupStepsLink') }}</a
        >
      </template>
    </i18n-t>
    <Tabs
      class="mcp-oauth-connections__tabs"
      header-no-padding
      content-no-x-padding
    >
      <Tab title="ChatGPT">
        <template v-if="chatGptInstallUrl">
          <div class="mcp-oauth-connections__install">
            <Button
              tag="a"
              type="secondary"
              :href="chatGptInstallUrl"
              target="_blank"
              rel="noopener noreferrer"
              data-test="mcp-oauth-chatgpt-install"
              >{{ $t('mcpOAuthConnections.addToChatGpt') }}</Button
            >
          </div>
          <MarkdownIt
            class="mcp-oauth-connections__instructions margin-bottom-1"
            :content="$t('mcpOAuthConnections.chatGptPluginInstructions')"
          ></MarkdownIt>
        </template>
        <MarkdownIt
          class="mcp-oauth-connections__instructions"
          data-test="mcp-oauth-chatgpt"
          :content="
            isHttps
              ? $t('mcpOAuthConnections.chatGptInstructions')
              : $t('mcpOAuthConnections.chatGptNeedsHttps')
          "
        ></MarkdownIt>
      </Tab>
      <Tab title="Claude">
        <div v-if="claudeInstallUrl" class="mcp-oauth-connections__install">
          <Button
            tag="a"
            type="secondary"
            :href="claudeInstallUrl"
            target="_blank"
            rel="noopener noreferrer"
            data-test="mcp-oauth-claude-install"
            >{{ $t('mcpOAuthConnections.addToClaude') }}</Button
          >
        </div>
        <MarkdownIt
          class="mcp-oauth-connections__instructions"
          data-test="mcp-oauth-claude"
          :content="claudeInstructions"
          open-links-in-new-tab
        ></MarkdownIt>
      </Tab>
      <Tab title="Claude Code">
        <MarkdownIt
          class="mcp-oauth-connections__instructions margin-bottom-1"
          :content="$t('mcpOAuthConnections.claudeCodePluginInstructions')"
        ></MarkdownIt>
        <pre
          class="margin-bottom-2"
        ><code class="mcp-oauth-connections__code" data-test="mcp-oauth-claude-code-plugin">/plugin marketplace add baserow/baserow-mcp
/plugin install baserow@baserow</code></pre>
        <MarkdownIt
          class="mcp-oauth-connections__instructions margin-bottom-1"
          :content="$t('mcpOAuthConnections.claudeCodeServerInstructions')"
        ></MarkdownIt>
        <pre><code class="mcp-oauth-connections__code">claude mcp add --transport http baserow {{ mcpUrl }}</code></pre>
      </Tab>
      <Tab title="Cursor">
        <div v-if="cursorInstallUrl" class="mcp-oauth-connections__install">
          <Button
            tag="a"
            type="secondary"
            :href="cursorInstallUrl"
            target="_blank"
            rel="noopener noreferrer"
            data-test="mcp-oauth-cursor-install"
            >{{ $t('mcpOAuthConnections.addToCursor') }}</Button
          >
        </div>
        <MarkdownIt
          class="mcp-oauth-connections__instructions margin-bottom-1"
          :content="$t('mcpOAuthConnections.cursorInstructions')"
        ></MarkdownIt>
        <pre><code class="mcp-oauth-connections__code">{
  "mcpServers": {
    "baserow": {
      "url": "{{ mcpUrl }}"
    }
  }
}</code></pre>
      </Tab>
      <Tab title="VS Code">
        <div v-if="vsCodeInstallUrl" class="mcp-oauth-connections__install">
          <Button
            tag="a"
            type="secondary"
            :href="vsCodeInstallUrl"
            target="_blank"
            rel="noopener noreferrer"
            data-test="mcp-oauth-vscode-install"
            >{{ $t('mcpOAuthConnections.addToVsCode') }}</Button
          >
        </div>
        <MarkdownIt
          class="mcp-oauth-connections__instructions margin-bottom-1"
          :content="$t('mcpOAuthConnections.vsCodeInstructions')"
        ></MarkdownIt>
        <pre><code class="mcp-oauth-connections__code">{
  "servers": {
    "baserow": {
      "type": "http",
      "url": "{{ mcpUrl }}"
    }
  }
}</code></pre>
      </Tab>
      <Tab :title="$t('mcpOAuthConnections.otherApps')">
        <MarkdownIt
          class="mcp-oauth-connections__instructions margin-bottom-1"
          :content="$t('mcpOAuthConnections.codexInstructions')"
        ></MarkdownIt>
        <pre
          class="margin-bottom-2"
        ><code class="mcp-oauth-connections__code">codex mcp add baserow --url {{ mcpUrl }}
codex mcp login baserow</code></pre>
        <MarkdownIt
          class="mcp-oauth-connections__instructions margin-bottom-1"
          :content="$t('mcpOAuthConnections.geminiInstructions')"
        ></MarkdownIt>
        <pre
          class="margin-bottom-2"
        ><code class="mcp-oauth-connections__code">gemini mcp add -s user -t http baserow {{ mcpUrl }}</code></pre>
        <MarkdownIt
          class="mcp-oauth-connections__instructions margin-bottom-1"
          :content="$t('mcpOAuthConnections.otherAppsInstructions')"
        ></MarkdownIt>
        <pre><code class="mcp-oauth-connections__code">npx add-mcp {{ mcpUrl }} -n baserow -g
npx skills add baserow/baserow-mcp</code></pre>
      </Tab>
    </Tabs>
    <h3 class="mcp-oauth-connections__title">
      {{ $t('mcpOAuthConnections.connectedApps') }}
    </h3>
    <p
      v-if="!connections.length"
      class="mcp-oauth-connections__empty"
      data-test="mcp-oauth-empty"
    >
      {{ $t('mcpOAuthConnections.noConnections') }}
    </p>
    <div
      v-for="connection in connections"
      :key="connection.id"
      class="mcp-oauth-connections__item"
      :data-test="`mcp-oauth-connection-${connection.id}`"
    >
      <div class="mcp-oauth-connections__avatar">
        {{ initial(connection.client_name) }}
      </div>
      <div class="mcp-oauth-connections__info">
        <div class="mcp-oauth-connections__name">
          <span class="mcp-oauth-connections__client">{{
            connection.client_name
          }}</span>
          <Badge
            v-if="connection.verified"
            size="small"
            data-test="mcp-oauth-published"
            >{{
              $t('mcpOAuthConnections.publishedBy', {
                host: connection.verified_host,
              })
            }}</Badge
          >
          <Badge
            v-if="connection.expired"
            v-tooltip="$t('mcpOAuthConnections.expiredTooltip')"
            color="yellow"
            size="small"
            data-test="mcp-oauth-expired"
            >{{ $t('mcpOAuthConnections.expired') }}</Badge
          >
        </div>
        <div class="mcp-oauth-connections__meta">
          {{ connection.workspace_name }} ·
          {{ toolCount(connection.tool_count) }} ·
          {{ connectedOn(connection.created) }}
        </div>
        <div
          v-if="toolsOff(connection) > 0"
          class="mcp-oauth-connections__tools-off"
          data-test="mcp-oauth-tools-off"
        >
          {{
            $t('mcpOAuthConnections.toolsOff', {
              count: toolsOff(connection),
            })
          }}
        </div>
      </div>
      <Button
        type="secondary"
        size="small"
        data-test="mcp-oauth-edit-tools"
        @click="editTools(connection)"
        >{{ $t('mcpOAuthConnections.editTools') }}</Button
      >
      <Button
        type="secondary"
        size="small"
        :loading="disconnecting === connection.id"
        :disabled="disconnecting === connection.id"
        data-test="mcp-oauth-disconnect"
        @click="disconnect(connection)"
        >{{
          confirming === connection.id
            ? $t('mcpOAuthConnections.confirmDisconnect')
            : $t('mcpOAuthConnections.disconnect')
        }}</Button
      >
    </div>
    <Modal ref="toolsModal" small @hidden="editing = null">
      <template v-if="editing" #content>
        <h2 class="box__title">
          {{
            $t('mcpOAuthConnections.editToolsTitle', {
              client: editing.client_name,
            })
          }}
        </h2>
        <p class="mcp-oauth-connections__modal-description">
          {{
            $t('mcpOAuthConnections.editToolsDescription', {
              workspace: editing.workspace_name,
            })
          }}
        </p>
        <McpToolPicker v-model="pickedTools" :tools="tools" :groups="groups" />
        <div class="mcp-oauth-connections__modal-actions">
          <Button type="secondary" @click="toolsModal.hide()">{{
            $t('action.cancel')
          }}</Button>
          <Button
            type="primary"
            :loading="savingTools === editing.id"
            :disabled="savingTools === editing.id || !pickedTools.length"
            data-test="mcp-oauth-save-tools"
            @click="saveTools"
            >{{ $t('mcpOAuthConnections.saveTools') }}</Button
          >
        </div>
      </template>
    </Modal>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import McpToolPicker from '@baserow/modules/core/components/mcp/McpToolPicker'
import moment from '@baserow/modules/core/moment'
import MCPOAuthService from '@baserow/modules/core/services/mcpOAuth'
import { notifyIf } from '@baserow/modules/core/utils/error'
import {
  grantedToolNames,
  listedTools,
} from '@baserow/modules/core/utils/mcpTools'
import { copyToClipboard } from '@baserow/modules/database/utils/clipboard'

const emit = defineEmits(['loaded'])

const { $client } = useNuxtApp()
const { t } = useI18n()
const config = useRuntimeConfig()

const loaded = ref(false)
const mcpUrl = ref('')
const connections = ref([])
// Every tool a connection can be given, and their groups.
const tools = ref([])
const groups = ref([])
const toolsModal = ref(null)
// The connection whose tools are being edited.
const editing = ref(null)
const pickedTools = ref([])
// The id of the connection whose tools are being saved.
const savingTools = ref(null)
const confirming = ref(null)
const disconnecting = ref(null)
const copied = ref(null)

const docsUrl = 'https://baserow.io/user-docs/mcp-server'

// One-click installs for the apps that support them. They carry this
// instance's URL, so they also work on self-hosted Baserow.
// The URL with an ASCII hostname (punycode) and percent-encoded path, so a
// non-Latin instance URL can go through `btoa()`. Null if it doesn't parse.
const asciiMcpUrl = computed(() => {
  try {
    return new URL(mcpUrl.value).href
  } catch {
    return null
  }
})
// ChatGPT and Claude connect from the internet, so a plain HTTP instance can't be
// added to them.
const isHttps = computed(() => !!asciiMcpUrl.value?.startsWith('https://'))
// A published plugin always connects to the instance it was made for, so its link
// is only set in that instance's environment.
const chatGptInstallUrl = computed(() =>
  isHttps.value ? config.public.baserowMcpChatgptPluginUrl : null
)
const claudePluginUrl = computed(() => config.public.baserowMcpClaudePluginUrl)
const claudeConnectorQuery = computed(
  () =>
    `modal=add-custom-connector&connectorName=Baserow&connectorUrl=${encodeURIComponent(asciiMcpUrl.value)}`
)
const claudeInstallUrl = computed(() => {
  if (!isHttps.value) {
    return null
  }
  return (
    claudePluginUrl.value ||
    `https://claude.ai/customize/connectors?${claudeConnectorQuery.value}`
  )
})
const claudeInstructions = computed(() => {
  if (!isHttps.value) {
    return t('mcpOAuthConnections.claudeNeedsHttps')
  }
  if (claudePluginUrl.value) {
    return t('mcpOAuthConnections.claudePluginInstructions')
  }
  return t('mcpOAuthConnections.claudeInstructions', {
    organizationUrl: `https://claude.ai/admin-settings/connectors?${claudeConnectorQuery.value}`,
  })
})
const cursorInstallUrl = computed(() => {
  if (!asciiMcpUrl.value) {
    return null
  }
  const encodedConfig = btoa(JSON.stringify({ url: asciiMcpUrl.value }))
  return `https://cursor.com/install-mcp?name=baserow&config=${encodeURIComponent(encodedConfig)}`
})
const vsCodeInstallUrl = computed(() => {
  if (!asciiMcpUrl.value) {
    return null
  }
  const serverConfig = JSON.stringify({ type: 'http', url: asciiMcpUrl.value })
  return `https://vscode.dev/redirect/mcp/install?name=baserow&config=${encodeURIComponent(serverConfig)}`
})

onMounted(async () => {
  try {
    const { data } = await MCPOAuthService($client).fetchConnections()
    mcpUrl.value = data.mcp_url
    connections.value = data.connections
    tools.value = data.tools || []
    groups.value = data.groups || []
    loaded.value = true
  } catch (error) {
    notifyIf(error)
  }
  emit('loaded', loaded.value)
})

function initial(name) {
  return (name || '').trim().charAt(0).toUpperCase()
}

function toolCount(count) {
  return t('mcpOAuthConnections.tools', { count })
}

function connectedOn(created) {
  return t('mcpOAuthConnections.connectedOn', {
    date: moment.utc(created).local().format('L'),
  })
}

const pickableTools = computed(() => listedTools(tools.value, groups.value))

// Tools the connection could use but doesn't have. New tools are never turned on
// for an existing connection, so this is where the user finds them.
function toolsOff(connection) {
  const allowed = new Set(connection.allowed_tools || [])
  return pickableTools.value.filter((tool) => !allowed.has(tool.name)).length
}

function editTools(connection) {
  editing.value = connection
  pickedTools.value = grantedToolNames(
    tools.value,
    connection.allowed_tools || []
  )
  toolsModal.value.show()
}

async function saveTools() {
  const id = editing.value.id
  savingTools.value = id
  try {
    const { data } = await MCPOAuthService($client).updateTools(
      id,
      pickedTools.value
    )
    connections.value = connections.value.map((c) =>
      c.id === data.id ? data : c
    )
    // The modal may have been closed, or opened for another app, meanwhile.
    if (editing.value?.id === id) {
      toolsModal.value.hide()
    }
  } catch (error) {
    notifyIf(error)
  }
  if (savingTools.value === id) {
    savingTools.value = null
  }
}

function copyUrl() {
  copyToClipboard(mcpUrl.value)
  copied.value.show()
}

/**
 * The first click asks for confirmation, the second one deletes the grant,
 * which also revokes the app's tokens.
 */
async function disconnect(connection) {
  if (confirming.value !== connection.id) {
    confirming.value = connection.id
    return
  }
  disconnecting.value = connection.id
  try {
    await MCPOAuthService($client).disconnect(connection.id)
    connections.value = connections.value.filter((c) => c.id !== connection.id)
  } catch (error) {
    notifyIf(error)
  }
  confirming.value = null
  disconnecting.value = null
}
</script>
