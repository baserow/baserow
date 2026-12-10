import {
  PublicChatAgentChannelType,
  WebsiteWidgetAgentChannelType,
} from '@baserow_enterprise/agent/agentChannelTypes'
import {
  ChannelsAgentConfigurationSectionType,
  PermissionsAgentConfigurationSectionType,
} from '@baserow_enterprise/agentConfigurationSectionTypes'
import { RowCommentPostedAgentTriggerType } from '@baserow_enterprise/agent/agentTriggerTypes'
/** Register Enterprise agent controls only when the Agent feature is loaded. */
export default async function register(nuxtApp) {
  const { $registry } = nuxtApp
  const context = { app: nuxtApp }
  $registry.register(
    'agentConfigurationSection',
    new ChannelsAgentConfigurationSectionType(context)
  )
  $registry.register(
    'agentChannelType',
    new PublicChatAgentChannelType(context)
  )
  $registry.register(
    'agentChannelType',
    new WebsiteWidgetAgentChannelType(context)
  )
  $registry.register(
    'agentConfigurationSection',
    new PermissionsAgentConfigurationSectionType(context)
  )
  $registry.register(
    'agentTriggerType',
    new RowCommentPostedAgentTriggerType(context)
  )
}
