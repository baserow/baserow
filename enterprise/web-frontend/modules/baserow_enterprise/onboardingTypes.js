import { nextTick } from 'vue'
import { OnboardingType } from '@baserow/modules/core/onboardingTypes'
import { DatabaseOnboardingType } from '@baserow/modules/database/onboardingTypes'
import DatabaseAppLayoutPreview from '@baserow/modules/database/components/onboarding/DatabaseAppLayoutPreview'
import { pageFinished } from '@baserow/modules/core/utils/routing.js'
import AIPromptStep from '@baserow_enterprise/components/onboarding/AIPromptStep'
import AssistantOnboardingMessage from '@baserow_enterprise/components/assistant/AssistantOnboardingMessage.vue'
import { ASSISTANT_RUN_TYPE } from '@baserow_enterprise/chatRunTypes'
import { AIDatabaseOnboardingStepType } from '@baserow_enterprise/databaseOnboardingStepTypes'
import {
  setOnboardingRunId,
  storePanelOpen,
} from '@baserow_enterprise/utils/assistantTabStorage'

export class AIPromptOnboardingType extends OnboardingType {
  static getType() {
    return 'ai_prompt'
  }

  getOrder() {
    return 5050
  }

  getFormComponent() {
    return AIPromptStep
  }

  getPreviewComponent() {
    return DatabaseAppLayoutPreview
  }

  condition(data) {
    const database = data[DatabaseOnboardingType.getType()]
    return database?.type === AIDatabaseOnboardingStepType.getType()
  }

  async complete(data, responses) {
    const { $i18n: i18n } = this.app
    const workspace = responses[DatabaseOnboardingType.getType()].workspace

    await this.app.$store.dispatch('workspace/select', workspace)

    const stepData = data[this.getType()]
    const message = [
      i18n.t('aiPromptOnboardingType.prompt', { prompt: stepData.prompt }),
      i18n.t('aiPromptOnboardingType.context', {
        industry: stepData.industry,
        team: stepData.team,
      }),
      i18n.t('aiPromptOnboardingType.language', {
        language: stepData.language,
      }),
    ].join(' ')

    return await this.handOff(message, workspace)
  }

  /**
   * Starts the run that builds the database and returns at once. The run doesn't
   * depend on this page: after a reload, Kuma's panel in the workspace shows it and
   * opens the first table it created when it's done.
   */
  async handOff(message, workspace) {
    const { runId } = await this.app.$store.dispatch('assistant/startRun', {
      message,
      workspace,
    })
    if (!runId) throw new Error('Kuma could not start building the database.')
    storePanelOpen(true)
    setOnboardingRunId(runId)
    return { workspace, runId }
  }

  /**
   * Shows Kuma's reasoning until the database is built.
   */
  async waitUntilReady(data, responses, callback) {
    const { $store: store, $registry: registry } = this.app
    const response = responses[this.getType()]
    const follower = store.getters['chatRuns/getFollower'](response.runId)
    callback(null, AssistantOnboardingMessage)
    await store.dispatch('chatRuns/waitUntilFinished', response.runId)
    response.table = registry
      .get('chatRunType', ASSISTANT_RUN_TYPE)
      .getOnboardingTable(follower)
  }

  getCompletedRoute(data, responses) {
    const response = responses[this.getType()]
    nextTick(async () => {
      await pageFinished(this.app)
      await this.app.$bus.$emit('toggle-right-sidebar', true)
    })
    if (response.table) {
      setOnboardingRunId(null)
      return {
        name: 'database-table',
        params: {
          databaseId: response.table.database_id,
          tableId: response.table.table_id,
        },
      }
    }
    return {
      name: 'workspace',
      params: { workspaceId: response.workspace.id },
    }
  }
}
