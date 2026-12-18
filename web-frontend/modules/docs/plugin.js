import { DocsApplicationType } from '@baserow/modules/docs/applicationTypes'
import { DocsPageMentionNotificationType } from '@baserow/modules/docs/notificationTypes'
import { registerRealtimeEvents } from '@baserow/modules/docs/utils/pageSync'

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
    registerRealtimeEvents($realtime)
  },
})
