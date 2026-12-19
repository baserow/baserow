import { DocsApplicationType } from '@baserow/modules/docs/applicationTypes'
import {
  DocsCommentMentionNotificationType,
  DocsCommentNotificationType,
  DocsPageMentionNotificationType,
} from '@baserow/modules/docs/notificationTypes'
import { registerCommentRealtimeEvents } from '@baserow/modules/docs/utils/comments'
import { registerRealtimeEvents } from '@baserow/modules/docs/utils/pageSync'
import { DocsPageSearchType } from '@baserow/modules/docs/searchTypes'
import { searchTypeRegistry } from '@baserow/modules/core/search/types/registry'

export default defineNuxtPlugin({
  name: 'docs',
  dependsOn: ['core', 'store', 'realtime'],
  setup(nuxtApp) {
    const { $registry, $realtime } = nuxtApp
    $registry.register('application', new DocsApplicationType({ app: nuxtApp }))
    $registry.register(
      'notification',
      new DocsPageMentionNotificationType({ app: nuxtApp })
    )
    $registry.register(
      'notification',
      new DocsCommentMentionNotificationType({ app: nuxtApp })
    )
    $registry.register(
      'notification',
      new DocsCommentNotificationType({ app: nuxtApp })
    )
    registerRealtimeEvents($realtime)
    registerCommentRealtimeEvents($realtime)
    searchTypeRegistry.register(new DocsPageSearchType({ app: nuxtApp }))
  },
})
