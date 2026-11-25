import { PermissionsAgentConfigurationSectionType } from '@baserow_enterprise/agentConfigurationSectionTypes'
import { RowCommentPostedAgentTriggerType } from '@baserow_enterprise/agent/agentTriggerTypes'
/** Register Enterprise agent controls only when the Agent feature is loaded. */
export default async function register(nuxtApp) {
  const { $registry } = nuxtApp
  const context = { app: nuxtApp }
  $registry.register(
    'agentConfigurationSection',
    new PermissionsAgentConfigurationSectionType(context)
  )
  $registry.register(
    'agentTriggerType',
    new RowCommentPostedAgentTriggerType(context)
  )
}
