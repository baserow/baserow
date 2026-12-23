import {
  ScopesInvitationDataType,
  TeamsInvitationDataType,
} from '@baserow_enterprise/invitationDataTypes'
import {
  AutomaticSnapshotFailedNotificationType,
  ApplicationUserLimitNotificationType,
  DataScanNewResultsNotificationType,
  PeriodicDataSyncDeactivatedNotificationType,
  TwoWayDataSyncUpdateFiledNotificationType,
  TwoWaySyncDeactivatedNotificationType,
} from '@baserow_enterprise/notificationTypes'
import {
  RowCommentTriggerPaidFeature,
  AutomaticSnapshotsPaidFeature,
  AdvancedWebhooksPaidFeature,
  AuditLogPaidFeature,
  BuilderBrandingPaidFeature,
  BuilderCustomCodePaidFeature,
  BuilderFileInputElementPaidFeature,
  BuilderGraphElementPaidFeature,
  BuilderHTMLElementPaidFeature,
  CodeRunnerPaidFeature,
  CoBrandingPaidFeature,
  DataScannerPaidFeature,
  DataSyncPaidFeature,
  DateDependencyPaidFeature,
  FieldLevelPermissionsPaidFeature,
  RBACPaidFeature,
  SSOPaidFeature,
  SupportPaidFeature,
  SemanticSearchPaidFeature,
  MicrosoftTeamsPaidFeature,
  XLSFileReaderPaidFeature,
} from '@baserow_enterprise/paidFeatures'
import { LocalBaserowSemanticSearchToolPresentationType } from '@baserow_enterprise/agentToolPresentationTypes'
import {
  CreateRowCommentsToolPresentationType,
  ListRowCommentsToolPresentationType,
  SearchRowCommentsToolPresentationType,
} from '@baserow_enterprise/agent/toolPresentationTypes'
import { AssistantChatRunType } from '@baserow_enterprise/chatRunTypes'
import {
  storeChatUuid,
  setOnboardingRunId,
} from '@baserow_enterprise/utils/assistantTabStorage'
import { KumaAIProviderModelFeatureType } from '@baserow_enterprise/aiProviderModelFeatureTypes'
import {
  AuditLogExportJobType,
  DataScanResultExportJobType,
} from '@baserow_enterprise/jobTypes'
import {
  AuditLogType,
  AuthProvidersType,
  DataScannerType,
} from '@baserow_enterprise/adminTypes'
import authProviderAdminStore from '@baserow_enterprise/store/authProviderAdmin'
import assistantStore from '@baserow_enterprise/store/assistant'
import { TeamsWorkspaceSettingsPageType } from '@baserow_enterprise/workspaceSettingsPageTypes'
import {
  EnterpriseRolesIdentityExtensionType,
  EnterpriseTeamsIdentityExtensionType,
} from '@baserow_enterprise/identityExtensionTypes'
import { EnterpriseTeamsIdentitySettingsType } from '@baserow_enterprise/identitySettingsTypes'
import { TeamSubjectType } from '@baserow_enterprise/subjectTypes.jsx'
import {
  ScopeInvitationTargetType,
  TeamInvitationTargetType,
} from '@baserow_enterprise/invitationTargetTypes'
import {
  MemberInvitationRouteType,
  TeamMembersInvitationRouteType,
} from '@baserow_enterprise/invitationRouteTypes'
import { EnterpriseMembersPagePluginType } from '@baserow_enterprise/membersPagePluginTypes'
import { EnterprisePlugin } from '@baserow_enterprise/plugins'

/** Register shared shell features; application-specific UI is initialized separately. */
export default async function register(nuxtApp) {
  const { $registry, $store } = nuxtApp
  const context = { app: nuxtApp }
  $registry.register('invitationData', new ScopesInvitationDataType(context))
  $registry.register('invitationData', new TeamsInvitationDataType(context))
  $registry.register(
    'notification',
    new AutomaticSnapshotFailedNotificationType(context)
  )
  $registry.register('paidFeature', new RowCommentTriggerPaidFeature(context))
  $registry.register('paidFeature', new AutomaticSnapshotsPaidFeature(context))
  $registry.register(
    'toolPresentation',
    new LocalBaserowSemanticSearchToolPresentationType(context)
  )

  for (const ToolType of [
    CreateRowCommentsToolPresentationType,
    ListRowCommentsToolPresentationType,
    SearchRowCommentsToolPresentationType,
  ]) {
    $registry.register('toolPresentation', new ToolType(context))
  }
  $registry.register(
    'aiProviderModelFeature',
    new KumaAIProviderModelFeatureType(context)
  )
  $registry.register('plugin', new EnterprisePlugin(context))
  $store.registerModuleNuxtSafe('authProviderAdmin', authProviderAdminStore)
  $store.registerModuleNuxtSafe('assistant', assistantStore)
  $registry.register('chatRunType', new AssistantChatRunType(context))
  if (import.meta.client) {
    $store.watch(
      (_, getters) => getters['auth/isAuthenticated'],
      (authenticated) => {
        if (!authenticated) {
          storeChatUuid(null)
          setOnboardingRunId(null)
          $store.dispatch('assistant/reset')
          $store.commit('assistant/SET_UI_LOCATION', null)
        }
      },
      { flush: 'sync' }
    )
  }

  $registry.register('admin', new AuthProvidersType(context))
  $registry.register('admin', new AuditLogType(context))
  $registry.register('admin', new DataScannerType(context))
  $registry.register('plugin', new EnterprisePlugin(context))
  $registry.register(
    'membersPagePlugins',
    new EnterpriseMembersPagePluginType(context)
  )
  $registry.register(
    'workspaceSettingsPage',
    new TeamsWorkspaceSettingsPageType(context)
  )
  $registry.register(
    'identityExtension',
    new EnterpriseTeamsIdentityExtensionType(context)
  )
  $registry.register(
    'identityExtension',
    new EnterpriseRolesIdentityExtensionType(context)
  )
  $registry.register(
    'identitySettings',
    new EnterpriseTeamsIdentitySettingsType(context)
  )
  $registry.register('subject', new TeamSubjectType(context))
  $registry.register('invitationTarget', new ScopeInvitationTargetType(context))
  $registry.register('invitationRoute', new MemberInvitationRouteType(context))
  $registry.register('invitationTarget', new TeamInvitationTargetType(context))
  $registry.register(
    'invitationRoute',
    new TeamMembersInvitationRouteType(context)
  )
  $registry.register('job', new AuditLogExportJobType(context))
  $registry.register('job', new DataScanResultExportJobType(context))
  $registry.register(
    'notification',
    new PeriodicDataSyncDeactivatedNotificationType(context)
  )
  $registry.register(
    'notification',
    new TwoWayDataSyncUpdateFiledNotificationType(context)
  )
  $registry.register(
    'notification',
    new TwoWaySyncDeactivatedNotificationType(context)
  )
  $registry.register(
    'notification',
    new DataScanNewResultsNotificationType(context)
  )
  $registry.register(
    'notification',
    new ApplicationUserLimitNotificationType(context)
  )
  $registry.register('paidFeature', new SSOPaidFeature(context))
  $registry.register('paidFeature', new AuditLogPaidFeature(context))
  $registry.register('paidFeature', new RBACPaidFeature(context))
  $registry.register('paidFeature', new DataSyncPaidFeature(context))
  $registry.register('paidFeature', new CoBrandingPaidFeature(context))
  $registry.register('paidFeature', new AdvancedWebhooksPaidFeature(context))
  $registry.register(
    'paidFeature',
    new FieldLevelPermissionsPaidFeature(context)
  )
  $registry.register('paidFeature', new SupportPaidFeature(context))
  $registry.register('paidFeature', new BuilderBrandingPaidFeature(context))
  $registry.register('paidFeature', new BuilderCustomCodePaidFeature(context))
  $registry.register(
    'paidFeature',
    new BuilderFileInputElementPaidFeature(context)
  )
  $registry.register('paidFeature', new BuilderGraphElementPaidFeature(context))
  $registry.register('paidFeature', new BuilderHTMLElementPaidFeature(context))
  $registry.register('paidFeature', new CodeRunnerPaidFeature(context))
  $registry.register('paidFeature', new MicrosoftTeamsPaidFeature(context))
  $registry.register('paidFeature', new XLSFileReaderPaidFeature(context))
  $registry.register('paidFeature', new SemanticSearchPaidFeature(context))
  $registry.register('paidFeature', new DataScannerPaidFeature(context))
  $registry.register('paidFeature', new DateDependencyPaidFeature(context))
}
