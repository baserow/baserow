import { NotificationType } from '@baserow/modules/core/notificationTypes'
import NotificationSenderInitialsIcon from '@baserow/modules/core/components/notifications/NotificationSenderInitialsIcon'
import DocsPageMentionNotification from '@baserow/modules/docs/components/DocsPageMentionNotification'

export class DocsPageMentionNotificationType extends NotificationType {
  static getType() {
    return 'docs_page_mention'
  }

  getIconComponent() {
    return NotificationSenderInitialsIcon
  }

  getContentComponent() {
    return DocsPageMentionNotification
  }

  getRoute(notificationData) {
    return {
      name: 'docs-page',
      params: {
        docsId: notificationData.docs_id,
        pageId: notificationData.page_id,
      },
    }
  }
}
