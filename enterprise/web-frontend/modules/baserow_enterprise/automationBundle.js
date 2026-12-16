import {
  LocalBaserowRowCommentPostedTriggerNodeType,
  CoreCodeActionNodeType,
  MicrosoftTeamsWriteMessageActionNodeType,
  CoreXLSFileReaderActionNodeType,
  LocalBaserowSemanticSearchActionNodeType,
} from '@baserow_enterprise/automation/nodeTypes'

/** Register this feature only when its application is used. */
export default async function register(nuxtApp) {
  const { $config, $registry } = nuxtApp
  const context = { app: nuxtApp }
  $registry.register(
    'node',
    new LocalBaserowRowCommentPostedTriggerNodeType(context)
  )

  $registry.register(
    'node',
    new LocalBaserowSemanticSearchActionNodeType(context)
  )
  if ($config.public.baserowEnterpriseCodeRunnerDefaultType) {
    $registry.register('node', new CoreCodeActionNodeType(context))
  }
  $registry.register(
    'node',
    new MicrosoftTeamsWriteMessageActionNodeType(context)
  )
  $registry.register('node', new CoreXLSFileReaderActionNodeType(context))
}
