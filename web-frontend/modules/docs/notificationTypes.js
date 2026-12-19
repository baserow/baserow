import { NotificationType } from '@baserow/modules/core/notificationTypes'
import NotificationSenderInitialsIcon from '@baserow/modules/core/components/notifications/NotificationSenderInitialsIcon'
import DocsPageMentionNotification from '@baserow/modules/docs/components/DocsPageMentionNotification'
import DocsCommentNotification from '@baserow/modules/docs/components/DocsCommentNotification'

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

export class DocsCommentMentionNotificationType extends NotificationType {
  static getType() {
    return 'docs_comment_mention'
  }

  getIconComponent() {
    return NotificationSenderInitialsIcon
  }

  getContentComponent() {
    return DocsCommentNotification
  }

  // Opens the page with the comment's thread.
  getRoute(notificationData) {
    return {
      name: 'docs-page',
      params: {
        docsId: notificationData.docs_id,
        pageId: notificationData.page_id,
      },
      query: { comment: notificationData.thread_id },
    }
  }
}

export class DocsCommentNotificationType extends DocsCommentMentionNotificationType {
  static getType() {
    return 'docs_comment'
  }
}
