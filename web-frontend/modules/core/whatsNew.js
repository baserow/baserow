import WhatsNewDemoAgent from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoAgent'
import WhatsNewDemoTemplate from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoTemplate'
import WhatsNewDemoDateFilter from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoDateFilter'
import WhatsNewDemoSelectSearch from '@baserow/modules/core/components/whatsNew/demos/WhatsNewDemoSelectSearch'

/**
 * The products a feature can belong to, with their icon. The page filters the
 * releases by product.
 */
export const WHATS_NEW_PRODUCTS = {
  database: { icon: 'iconoir-database' },
  builder: { icon: 'baserow-icon-application' },
  automation: { icon: 'baserow-icon-automation' },
  dashboard: { icon: 'baserow-icon-dashboard' },
  ai: { icon: 'iconoir-sparks' },
  core: { icon: 'iconoir-settings' },
}

/**
 * The releases shown on the What's new page, newest first. The newest one is
 * announced in a card, or in a modal when it is `major`, until the user has
 * seen its features. A feature `id` is stored in the `whats_new_seen` user
 * preference, so never change it once it shipped. `demo` is an optional
 * component that acts the feature out based on its `time` prop. `also` lists
 * smaller changes in one line each. See `.agents/skills/whats-new-release`.
 */
export const WHATS_NEW_RELEASES = [
  {
    version: '3.0.1',
    date: '2026-12-09',
    major: false,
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
    also: [
      {
        product: 'ai',
        title: 'whatsNew.aiModelsTitle',
        description: 'whatsNew.aiModelsDescription',
      },
      {
        product: 'builder',
        title: 'whatsNew.formFormulasTitle',
        description: 'whatsNew.formFormulasDescription',
      },
      {
        product: 'dashboard',
        title: 'whatsNew.numericFilterTitle',
        description: 'whatsNew.numericFilterDescription',
      },
      {
        product: 'builder',
        title: 'whatsNew.writeOnlyKeysTitle',
        description: 'whatsNew.writeOnlyKeysDescription',
      },
    ],
  },
  {
    version: '3.0.0',
    date: '2026-12-01',
    major: true,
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
    also: [
      {
        product: 'builder',
        title: 'whatsNew.builderEventsTitle',
        description: 'whatsNew.builderEventsDescription',
      },
      {
        product: 'automation',
        title: 'whatsNew.automationRetryTitle',
        description: 'whatsNew.automationRetryDescription',
      },
      {
        product: 'core',
        title: 'whatsNew.teamInvitesTitle',
        description: 'whatsNew.teamInvitesDescription',
      },
      {
        product: 'dashboard',
        title: 'whatsNew.dashboardMobileTitle',
        description: 'whatsNew.dashboardMobileDescription',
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
