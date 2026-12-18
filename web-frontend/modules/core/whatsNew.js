import WhatsNewDemoAgent from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoAgent'
import WhatsNewDemoTemplate from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoTemplate'
import WhatsNewDemoDateFilter from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoDateFilter'
import WhatsNewDemoSelectSearch from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoSelectSearch'

/**
 * The products a feature can belong to, with the colours of their badge and
 * avatar and the icon of their avatar.
 */
export const WHATS_NEW_PRODUCTS = {
  database: { badge: 'neutral', avatar: 'blue', icon: 'iconoir-database' },
  builder: {
    badge: 'purple',
    avatar: 'purple',
    icon: 'baserow-icon-application',
  },
  automation: {
    badge: 'green',
    avatar: 'green',
    icon: 'baserow-icon-automation',
  },
  dashboard: {
    badge: 'yellow',
    avatar: 'yellow',
    icon: 'baserow-icon-dashboard',
  },
  ai: { badge: 'cyan', avatar: 'cyan', icon: 'iconoir-sparks' },
  core: { badge: 'neutral', avatar: 'neutral', icon: 'iconoir-settings' },
}

/**
 * The releases shown on the What's new page, newest first. A feature `id` is
 * stored in the `whats_new_seen` user preference, so never change it once it
 * shipped. `demo` is an optional component that acts the feature out based on
 * its `time` prop, see `.agents/skills/whats-new-release`.
 */
export const WHATS_NEW_RELEASES = [
  {
    version: '3.0.1',
    date: '2026-12-09',
    fixes: 44,
    features: [
      {
        id: 'agent-builder',
        product: 'ai',
        title: 'whatsNew.agentBuilderTitle',
        description: 'whatsNew.agentBuilderDescription',
        demo: WhatsNewDemoAgent,
      },
      {
        id: 'application-templates',
        product: 'core',
        title: 'whatsNew.applicationTemplatesTitle',
        description: 'whatsNew.applicationTemplatesDescription',
        demo: WhatsNewDemoTemplate,
      },
      {
        id: 'dashboard-date-filter',
        product: 'dashboard',
        title: 'whatsNew.dashboardDateFilterTitle',
        description: 'whatsNew.dashboardDateFilterDescription',
        demo: WhatsNewDemoDateFilter,
      },
      {
        id: 'builder-select-search',
        product: 'builder',
        title: 'whatsNew.builderSelectSearchTitle',
        description: 'whatsNew.builderSelectSearchDescription',
        demo: WhatsNewDemoSelectSearch,
      },
    ],
  },
  {
    version: '3.0.0',
    date: '2026-12-01',
    fixes: 89,
    features: [
      {
        id: 'dashboard-filters',
        product: 'dashboard',
        title: 'whatsNew.dashboardFiltersTitle',
        description: 'whatsNew.dashboardFiltersDescription',
      },
      {
        id: 'dashboard-public-sharing',
        product: 'dashboard',
        title: 'whatsNew.dashboardPublicSharingTitle',
        description: 'whatsNew.dashboardPublicSharingDescription',
      },
      {
        id: 'automation-wait-node',
        product: 'automation',
        title: 'whatsNew.automationWaitNodeTitle',
        description: 'whatsNew.automationWaitNodeDescription',
        docsUrl: 'https://baserow.io/user-docs/workflow-automation',
      },
      {
        id: 'mcp-oauth',
        product: 'ai',
        title: 'whatsNew.mcpOauthTitle',
        description: 'whatsNew.mcpOauthDescription',
      },
    ],
  },
]

/**
 * Formats a release date such as `2026-12-09` in the given app locale, so the
 * server and the browser render the same text.
 */
export function formatWhatsNewDate(date, locale) {
  return new Intl.DateTimeFormat(locale, {
    dateStyle: 'medium',
    timeZone: 'UTC',
  }).format(new Date(date))
}

export const WHATS_NEW_CHANGELOG_URL =
  'https://github.com/baserow/baserow/blob/develop/changelog.md'
