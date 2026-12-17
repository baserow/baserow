import {
  googleSheetsWriteSchema,
  GoogleSheetsCreateSpreadsheetServiceType,
  GoogleSheetsCreateWorksheetServiceType,
  GoogleSheetsRenameWorksheetServiceType,
  GoogleSheetsDeleteWorksheetServiceType,
  GoogleSheetsAppendRowsServiceType,
  GoogleSheetsUpdateRangeServiceType,
  GoogleSheetsBatchUpdateValuesServiceType,
  GoogleSheetsClearRangeServiceType,
  GoogleSheetsInsertRowsServiceType,
  GoogleSheetsDeleteRowsServiceType,
} from '@baserow/modules/integrations/google/sheetsServiceTypes'
import { WorkflowActionType } from '@baserow/modules/core/workflowActionTypes'
import DatabaseWorkflowActionWithService from '@baserow/modules/database/components/field/DatabaseWorkflowActionWithService'
import OpenUrlWorkflowActionForm from '@baserow/modules/database/components/field/OpenUrlWorkflowActionForm'
import {
  LocalBaserowCreateRowServiceType,
  LocalBaserowUpdateRowServiceType,
  LocalBaserowDeleteRowServiceType,
} from '@baserow/modules/integrations/localBaserow/serviceTypes'
import {
  CoreHTTPRequestServiceType,
  CoreSMTPEmailServiceType,
  CoreStartWorkflowServiceType,
} from '@baserow/modules/integrations/core/serviceTypes'
import { SlackWriteMessageServiceType } from '@baserow/modules/integrations/slack/serviceTypes'
import { SlackBotIntegrationType } from '@baserow/modules/integrations/slack/integrationTypes'
import { GoogleGmailSendEmailServiceType } from '@baserow/modules/integrations/google/serviceTypes'
import { WORKFLOW_STATES } from '@baserow/modules/automation/components/enums'
import { resolveFormula } from '@baserow/modules/core/formula'
import RuntimeFormulaContext from '@baserow/modules/core/runtimeFormulaContext'
import {
  encodeUrlWhitespace,
  urlWithAllowedProtocol,
  FIELDS_UNAVAILABLE,
  TABLE_MISSING,
} from '@baserow/modules/database/utils/buttonField'
import {
  referencedActionIdsInConfig,
  workflowActionKey,
} from '@baserow/modules/database/utils/workflowActionReconciliation'

// A single select, link row, file or collaborator value. A Date is not one:
// it stringifies to something a URL can carry.
const isComposite = (value) =>
  value !== null && typeof value === 'object' && !(value instanceof Date)

// What the backend's own schema calls these, taken from a generated one rather
// than guessed. Only the shapes that change how a node renders are worth
// deriving: an array or an object can have children, everything else is a leaf.
// A number field really is a string, since the API returns it as one.
const JSON_TYPE_BY_FIELD_TYPE = {
  boolean: 'boolean',
  single_select: 'object',
  file: 'array',
  link_row: 'array',
  multiple_select: 'array',
  multiple_collaborators: 'array',
}

/**
 * Whether an action can be read by a later one. A type that returns nothing
 * contributes no node to the data explorer, and the dispatch fails the whole
 * click on a reference to one, so changing an action's type breaks every
 * reference to it just as moving it does.
 */
function producesResult(app, action) {
  if (!action?.type) {
    return false
  }
  return (
    app.$registry.get('databaseWorkflowActionType', action.type)
      .producesResult === true
  )
}

/**
 * Whether an action references one that no longer precedes it or no longer
 * returns anything, which a reorder, a delete or a type change can leave
 * behind. The reference is kept rather than cleared, so putting the other
 * action back makes it valid again.
 */
function staleReferenceError(app, workflowAction, applicationContext) {
  const actions = applicationContext?.workflowActions
  if (!Array.isArray(actions)) {
    return null
  }
  const index = actions.findIndex(
    (action) => workflowActionKey(action) === workflowActionKey(workflowAction)
  )
  if (index === -1) {
    return null
  }
  const before = new Map(
    actions
      .slice(0, index)
      .map((action) => [String(workflowActionKey(action)), action])
  )
  const referenced = referencedActionIdsInConfig(workflowAction).map(String)

  if (referenced.some((id) => !before.has(id))) {
    return app.$i18n.t('databaseWorkflowActionType.staleReference')
  }
  if (referenced.some((id) => !producesResult(app, before.get(id)))) {
    return app.$i18n.t('databaseWorkflowActionType.unreadableReference')
  }
  return null
}

/**
 * Whether an action writes to a field that is in the trash. The dispatch
 * refuses it rather than write the row without that value, unless there is an
 * integration, which drops the mapping instead. The form can't show the
 * mapping, since the field isn't in the table's field list any more, so this is
 * the only place the editor learns of it.
 */
function writesToTrashedField(workflowAction) {
  const service = workflowAction.service || {}
  if (service.integration_id) {
    return false
  }
  return (service.field_mappings || []).some(
    (mapping) => mapping.enabled && mapping.trashed === true
  )
}

/**
 * The integration an action sends through, among the ones the database can
 * use: its own, then the workspace ones. `fromWorkspace` says which, because
 * only workspace admins can change a workspace integration, in the workspace
 * settings, so a warning about one can't tell the reader to fix it from the
 * button.
 *
 * Null until both lists are loaded, which `fetchIntegrationsOnce` marks on the
 * database, since an empty list is what a load still running looks like. Also
 * null when it isn't in either list: the endpoints filter what the reader may
 * list, so absence means deleted or hidden and there is no telling which.
 *
 * @returns {{integration: Object, fromWorkspace: boolean}|null}
 */
function usableIntegration(app, applicationContext, integrationId) {
  const database = applicationContext?.database
  if (!integrationId || !database?._integrationsLoadedOnce) {
    return null
  }
  const getters = app.$store.getters
  const byId = ({ id }) => id === integrationId
  const own = getters['integration/getIntegrations'](database).find(byId)
  if (own) {
    return { integration: own, fromWorkspace: false }
  }
  const shared =
    getters['integration/getWorkspaceIntegrations'](database).find(byId)
  return shared ? { integration: shared, fromWorkspace: true } : null
}

/**
 * Whether fetching the target table's fields found no table. Its fields then
 * all report trashed, but only restoring the table heals the action.
 */
function targetsMissingTable(workflowAction, applicationContext) {
  const tableId = workflowAction.service?.table_id
  return (
    Boolean(tableId) &&
    applicationContext?.tableFields?.[tableId] === TABLE_MISSING
  )
}

/**
 * Base for a database workflow action backed by a service. No `execute`: a
 * click dispatches the sequence server side, so nothing runs in the browser.
 */
export class DatabaseWorkflowActionServiceType extends WorkflowActionType {
  get form() {
    return DatabaseWorkflowActionWithService
  }

  get label() {
    return this.serviceType.name
  }

  get icon() {
    return this.serviceType.icon
  }

  /** A logo drawn in place of a glyph, for the types the design gives one. */
  get image() {
    return null
  }

  /** Mirrors the backend's `is_frontend_only`: this runs on the server. */
  get isFrontendOnly() {
    return false
  }

  get serviceType() {
    throw new Error('Must be set on the type.')
  }

  /**
   * A row action returns the row it wrote, which a later action can read.
   */
  get producesResult() {
    return true
  }

  /**
   * Whether the form offers field mappings, and so needs the target table's
   * fields fetched for it.
   */
  get mapsFields() {
    return false
  }

  /**
   * Mirrors the backend's `captures_sample_data`: a type whose result nothing
   * can describe until a click has answered once.
   */
  get capturesSampleData() {
    return false
  }

  /** Extra props for a type that narrows what the shared form offers. */
  get serviceFormProps() {
    return {}
  }

  /** Whether the form offers an integration dropdown (ADR 006 section 4). */
  get needsIntegration() {
    return false
  }

  getFormProps({ workflowAction, database }) {
    return { workflowAction, database }
  }

  getErrorMessage(workflowAction, applicationContext) {
    const inherited = super.getErrorMessage(workflowAction, applicationContext)
    if (inherited) {
      return inherited
    }
    if (targetsMissingTable(workflowAction, applicationContext)) {
      return this.app.$i18n.t('databaseWorkflowActionType.tableTrashed')
    }
    if (this.mapsFields && writesToTrashedField(workflowAction)) {
      return this.app.$i18n.t('databaseWorkflowActionType.writesToTrashedField')
    }
    const serviceError = this.serviceType.getErrorMessage({
      service: workflowAction.service,
    })
    if (serviceError) {
      return serviceError
    }
    const staleReference = staleReferenceError(
      this.app,
      workflowAction,
      applicationContext
    )
    if (staleReference) {
      return staleReference
    }
    // What the server found when the action was last read, for a target the
    // editor can't see itself: a trashed table, database or integration.
    if (workflowAction.requires_reconfiguration === true) {
      return this.app.$i18n.t(
        'databaseWorkflowActionType.requiresReconfiguration'
      )
    }
    return null
  }

  getNewActionValues() {
    return { service: {} }
  }

  /**
   * Describes the row this action returns, so a later action can reference it.
   *
   * Derived from the target table's fields, which the action forms report up
   * to the sub-form, and filled out per field from the schema the backend
   * built for a saved action, which knows what a composite field contains.
   */
  getDataSchema(applicationContext, workflowAction) {
    const service = workflowAction.service
    const fields = applicationContext?.tableFields?.[service?.table_id]
    const savedProperties = service?.schema?.properties

    // A fetch that failed says the saved schema cannot be trusted either, since
    // it describes whichever table the action pointed at when it was saved.
    if (fields === FIELDS_UNAVAILABLE || fields === TABLE_MISSING) {
      return {
        type: 'object',
        title: this.label,
        properties: { id: this.rowIdProperty },
      }
    }

    // Which fields exist is the fetched list's to say, since the saved schema
    // describes whichever table the action pointed at when it was last saved
    // and the editor buffers a table change without clearing it. Until that
    // fetch lands the saved schema is all there is.
    if (!fields) {
      const saved = service?.schema
      if (saved?.properties) {
        return {
          ...saved,
          title: this.label,
          properties: this.withoutWriteOnly(saved.properties),
        }
      }
      return null
    }

    return {
      type: 'object',
      title: this.label,
      properties: {
        id: this.rowIdProperty,
        ...Object.fromEntries(
          fields
            .filter((field) => !this.isWriteOnly(field))
            .map((field) => {
              const key = `field_${field.id}`
              // Field ids are unique across tables, so a repointed action
              // matches nothing of the table it used to write to.
              return [
                key,
                {
                  type: JSON_TYPE_BY_FIELD_TYPE[field.type] ?? 'string',
                  ...savedProperties?.[key],
                  title: field.name,
                  metadata: field,
                },
              ]
            })
        ),
      },
    }
  }

  /**
   * "Id", matching the schema the backend builds, so the node does not rename
   * itself the first time the action is saved.
   */
  get rowIdProperty() {
    return {
      type: 'number',
      title: this.app.$i18n.t('dataProviderTypes.previousActionRowId'),
    }
  }

  isWriteOnly(field) {
    return this.app.$registry.get('field', field.type).isWriteOnlyField(field)
  }

  /**
   * The dispatch refuses to read a write only field, so offering one would
   * only build a formula that fails on click.
   */
  withoutWriteOnly(properties) {
    return Object.fromEntries(
      Object.entries(properties).filter(
        ([, property]) =>
          !property.metadata?.type || !this.isWriteOnly(property.metadata)
      )
    )
  }
}

/**
 * Opens a URL in the browser. No service: the backend hands it back to the
 * client to run, so this extends the core type rather than the one above.
 */
/**
 * Whether the browser loads the URL itself, rather than handing it to another
 * app the way it does `mailto:`, `tel:` or `ftp:`. A relative URL is this
 * site's, so it loads.
 */
function loadsPage(url) {
  // Any http base will do: it only has to make a relative URL parse.
  const { protocol } = new URL(url, 'http://baserow.invalid')
  return protocol === 'http:' || protocol === 'https:'
}

export class OpenUrlWorkflowActionType extends WorkflowActionType {
  static getType() {
    return 'open_url'
  }

  getOrder() {
    return 5
  }

  get form() {
    return OpenUrlWorkflowActionForm
  }

  get label() {
    return this.app.$i18n.t('databaseWorkflowActionType.openUrl')
  }

  get icon() {
    return 'iconoir-link'
  }

  /** Mirrors the backend's `is_frontend_only`: the browser opens the URL. */
  get isFrontendOnly() {
    return true
  }

  /**
   * The form needs no context beyond the default values it already gets.
   */
  getFormProps() {
    return {}
  }

  /**
   * Opening a URL produces nothing later actions can read, so it contributes
   * no node to the data explorer.
   */
  getDataSchema() {
    return null
  }

  get producesResult() {
    return false
  }

  getErrorMessage(workflowAction, applicationContext) {
    const inherited = super.getErrorMessage(workflowAction, applicationContext)
    if (inherited) {
      return inherited
    }
    if (!workflowAction.url?.formula) {
      return this.app.$i18n.t('databaseWorkflowActionType.noUrl')
    }
    return staleReferenceError(this.app, workflowAction, applicationContext)
  }

  /**
   * Nothing to seed: the form emits its own defaults on mount.
   */
  getNewActionValues() {
    return {}
  }

  /**
   * Resolves the action's URL formula against the clicked row and what the
   * actions before it returned.
   *
   * `fields` stringifies every value, which is what a URL needs; `row` returns
   * raw types and is for action arguments. A previous
   * action's result is raw too, so a composite value is refused rather than
   * stringified. A formula that resolves to nothing comes back as an empty
   * string; one that throws is left to `execute`, which reports it.
   */
  resolveUrl(workflowAction, { row, fields, previousActionResults = {} }) {
    const formulaObject = workflowAction.url
    if (!formulaObject?.formula) {
      return ''
    }
    const dataProviders = {
      fields: this.app.$registry.get('databaseDataProvider', 'fields'),
      previous_action: this.app.$registry.get(
        'databaseDataProvider',
        'previous_action'
      ),
    }
    const runtimeFormulaContext = new Proxy(
      new RuntimeFormulaContext(dataProviders, {
        row,
        fields,
        previousActionResults,
      }),
      {
        get(target, prop) {
          const value = target.get(prop)
          // A previous action's result is raw, so a single select, link row or
          // file is an object. Stringified it builds a URL out of JSON, which
          // `urlWithAllowedProtocol` then takes for a relative one.
          if (isComposite(value)) {
            throw new Error(`${prop} is not a value a URL can be built from.`)
          }
          return value
        },
      }
    )
    const resolved = resolveFormula(
      formulaObject,
      { get: (name) => this.app.$registry.get('runtimeFormulaFunction', name) },
      runtimeFormulaContext
    )
    if (resolved === null || resolved === undefined) {
      return ''
    }
    return encodeUrlWhitespace(`${resolved}`.trim())
  }

  /**
   * @returns {Promise<Boolean>} Whether the action ran. `false` stops the
   *   client actions after it, which would otherwise navigate away from the
   *   message this one just raised.
   */
  async execute({ workflowAction, applicationContext }) {
    let url
    try {
      url = urlWithAllowedProtocol(
        this.resolveUrl(workflowAction, applicationContext)
      )
    } catch (error) {
      // Nothing here may throw: this runs from a click handler, where a
      // rejection would go unhandled.
      url = ''
    }

    // Empty means the formula did not resolve for this row, or it built a
    // protocol we refuse to open. Say so instead of going nowhere.
    if (!url) {
      await this.app.$store.dispatch('toast/error', {
        title: this.app.$i18n.t('openUrlWorkflowAction.invalidUrlTitle'),
        message: this.app.$i18n.t('openUrlWorkflowAction.invalidUrlMessage'),
      })
      return false
    }

    if (workflowAction.target === 'blank' && loadsPage(url)) {
      // The button opened this tab on click, see `openNewTab` in the button
      // field mixin. Without one, or for a second new tab action, fall back
      // to opening it here.
      const tab = applicationContext.newTab?.take()
      if (tab) {
        // A link followed from inside the tab, so `noreferrer` still keeps
        // this page's URL from the site, as the fallback below does.
        const link = tab.document.createElement('a')
        link.href = url
        link.rel = 'noreferrer'
        tab.document.body.appendChild(link)
        link.click()
      } else {
        window.open(url, '_blank', 'noopener,noreferrer')
      }
    } else {
      // Also where a `mailto:` or `tel:` URL goes: another app takes it and
      // this page stays, where a new tab would be left empty.
      window.location.href = url
    }
    return true
  }
}

export class LocalBaserowCreateRowWorkflowActionType extends DatabaseWorkflowActionServiceType {
  static getType() {
    return 'local_baserow_create_row'
  }

  getOrder() {
    return 30
  }

  /** The design draws this one circled (Figma 5206:9610). */
  get icon() {
    return 'iconoir-plus-circle'
  }

  get mapsFields() {
    return true
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowCreateRowServiceType.getType()
    )
  }
}

export class LocalBaserowUpdateRowWorkflowActionType extends DatabaseWorkflowActionServiceType {
  static getType() {
    return 'local_baserow_update_row'
  }

  getOrder() {
    return 40
  }

  get mapsFields() {
    return true
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowUpdateRowServiceType.getType()
    )
  }
}

export class LocalBaserowDeleteRowWorkflowActionType extends DatabaseWorkflowActionServiceType {
  static getType() {
    return 'local_baserow_delete_row'
  }

  getOrder() {
    return 50
  }

  /** A button deletes the clicked row, so singular, as the design says. */
  get label() {
    return this.app.$i18n.t('databaseWorkflowActionType.deleteRow')
  }

  /**
   * The row is gone, so there is nothing for a later action to read.
   */
  getDataSchema() {
    return null
  }

  get producesResult() {
    return false
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      LocalBaserowDeleteRowServiceType.getType()
    )
  }
}

/**
 * Base for an action whose result comes from outside Baserow, so the service
 * describes it rather than a table's fields.
 */
export class DatabaseExternalWorkflowActionType extends DatabaseWorkflowActionServiceType {
  /**
   * The parts of the answer that are there whatever the endpoint replies. An
   * action that was only just added has no saved service, so without this it
   * is missing from the explorer until the field is saved and reopened.
   */
  get baselineDataSchema() {
    return null
  }

  /**
   * The service's own schema rather than the row shape the base builds. Null
   * leaves the action out of the explorer instead of describing it wrongly.
   */
  getDataSchema(applicationContext, workflowAction) {
    const schema =
      this.serviceType.getDataSchema(workflowAction.service || {}) ||
      this.baselineDataSchema
    if (!schema) {
      return null
    }
    // The service names its schema for itself, `HTTPRequest12Schema`, which is
    // what the explorer would show. Every other action shows its label.
    return { ...schema, title: this.label }
  }
}

export class CoreHTTPRequestWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'http_request'
  }

  getOrder() {
    return 10
  }

  get capturesSampleData() {
    return true
  }

  /** Offers an optional HTTP authentication, from the database or workspace. */
  get needsIntegration() {
    return true
  }

  getErrorMessage(workflowAction, applicationContext) {
    const inherited = super.getErrorMessage(workflowAction, applicationContext)
    if (inherited) {
      return inherited
    }
    const found = usableIntegration(
      this.app,
      applicationContext,
      workflowAction.service?.integration_id
    )
    // Quiet when it is not found, like the Slack action.
    if (!found) {
      return null
    }
    // The key is write-only, and left out of exports: the list only says
    // whether one is saved.
    if (!found.integration.has_key) {
      return this.app.$i18n.t(
        found.fromWorkspace
          ? 'databaseWorkflowActionType.httpAuthWorkspaceKeyMissing'
          : 'databaseWorkflowActionType.httpAuthKeyMissing'
      )
    }
    return null
  }

  /**
   * Every request answers with these, clicked or not. The body is left out:
   * only a real answer says what is in it. Matches what the backend builds
   * for a service with nothing captured.
   */
  get baselineDataSchema() {
    return {
      type: 'object',
      properties: {
        raw_body: { type: 'string', title: 'Raw body' },
        body_omitted: { type: 'boolean', title: 'Body omitted' },
        headers: {
          type: 'object',
          title: 'Headers',
          properties: {
            'Content-Type': {
              type: 'string',
              description: 'The MIME type of the response body',
            },
            'Content-Length': {
              type: 'number',
              description:
                'The length of the response body in octets (8-bit bytes)',
            },
            ETag: {
              type: 'string',
              description: 'An identifier for a specific version of a resource',
            },
          },
        },
        status_code: { type: 'number', title: 'Status code' },
      },
    }
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      CoreHTTPRequestServiceType.getType()
    )
  }
}

export class CoreSMTPEmailWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'smtp_email'
  }

  getOrder() {
    return 20
  }

  get icon() {
    return 'iconoir-mail'
  }

  get label() {
    return this.app.$i18n.t('databaseWorkflowActionType.sendEmail')
  }

  get serviceType() {
    return this.app.$registry.get('service', CoreSMTPEmailServiceType.getType())
  }

  /** Whether this installation can deliver through its own server. */
  get instanceSmtp() {
    return this.app.$store.getters['settings/get']?.instance_smtp || {}
  }

  /**
   * The form's own flag comes from a saved service and uses a looser rule, so
   * a button tells it with the one the backend refuses a click by.
   */
  get serviceFormProps() {
    return { instanceSmtpAvailable: this.instanceSmtp.available !== false }
  }

  /** Sent through an SMTP integration of the database where needed. */
  get needsIntegration() {
    return true
  }

  getNewActionValues() {
    return {
      service: {
        use_instance_smtp_settings: this.instanceSmtp.available !== false,
      },
    }
  }

  /**
   * Said before the generic reconfiguration message, which the server also
   * raises for these:
   *
   * - set to the instance server where this installation cannot deliver, with
   *   no integration picked yet;
   * - set to an integration whose host is blank, which is what a workspace
   *   import leaves, so the reader fills it in rather than looking in the
   *   trash. A workspace integration gets there by promoting one an import
   *   left blank, and its message says a workspace admin fills it in.
   *
   * Where the instance cannot deliver, an integration is what sends, so the
   * service's own checks (integration, sender) run as for one.
   */
  getErrorMessage(workflowAction, applicationContext) {
    const service = workflowAction.service
    const instanceUnavailable = this.instanceSmtp.available === false
    const staleInstance =
      instanceUnavailable && service?.use_instance_smtp_settings === true
    if (staleInstance && !service.integration_id) {
      return this.instanceSmtp.unavailable_reason === 'turned_off'
        ? this.app.$i18n.t('databaseWorkflowActionType.instanceSmtpTurnedOff')
        : this.app.$i18n.t('databaseWorkflowActionType.noInstanceSmtp')
    }
    const found = usableIntegration(
      this.app,
      applicationContext,
      service?.integration_id
    )
    if (found && !found.integration.host) {
      return this.app.$i18n.t(
        found.fromWorkspace
          ? 'databaseWorkflowActionType.smtpWorkspaceIntegrationIncomplete'
          : 'databaseWorkflowActionType.smtpIntegrationIncomplete'
      )
    }
    return super.getErrorMessage(
      staleInstance
        ? {
            ...workflowAction,
            service: { ...service, use_instance_smtp_settings: false },
          }
        : workflowAction,
      applicationContext
    )
  }
}

export class SlackWriteMessageWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'slack_write_message'
  }

  getOrder() {
    return 60
  }

  /** Drawn with the Slack logo rather than a glyph, as the design says. */
  get icon() {
    return null
  }

  get image() {
    // The integration type owns the asset, so the two cannot drift.
    return this.app.$registry.get(
      'integration',
      SlackBotIntegrationType.getType()
    ).image
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      SlackWriteMessageServiceType.getType()
    )
  }

  /** The bot is the credential the message goes out through. */
  get needsIntegration() {
    return true
  }

  /**
   * An export strips the token, so an imported bot keeps its name and looks
   * configured, also once it's promoted to the workspace. Said here rather
   * than after a doomed click.
   */
  getErrorMessage(workflowAction, applicationContext) {
    const inherited = super.getErrorMessage(workflowAction, applicationContext)
    if (inherited) {
      return inherited
    }
    const found = usableIntegration(
      this.app,
      applicationContext,
      workflowAction.service?.integration_id
    )
    // Quiet when it is not found. Saying it is gone would send someone to
    // replace a bot that works.
    if (!found) {
      return null
    }
    // The token is write-only: the list only says whether one is set.
    if (!found.integration.has_token) {
      return this.app.$i18n.t(
        found.fromWorkspace
          ? 'databaseWorkflowActionType.slackWorkspaceTokenMissing'
          : 'databaseWorkflowActionType.slackTokenMissing'
      )
    }
    return null
  }

  /**
   * Mirrors the backend's `generate_schema`, so a later action can point at
   * the message timestamp before anything is saved.
   */
  get baselineDataSchema() {
    return {
      type: 'object',
      properties: {
        // Under `data`, the way the dispatch answers.
        data: {
          type: 'object',
          title: this.app.$i18n.t('databaseWorkflowActionType.slackData'),
          properties: {
            ok: {
              type: 'boolean',
              title: this.app.$i18n.t('databaseWorkflowActionType.slackOk'),
            },
            channel: {
              type: 'string',
              title: this.app.$i18n.t(
                'databaseWorkflowActionType.slackChannel'
              ),
            },
            ts: {
              type: 'string',
              title: this.app.$i18n.t('databaseWorkflowActionType.slackTs'),
            },
          },
        },
      },
    }
  }
}

/**
 * Queues an automation workflow. Nothing comes back, so it is not an
 * external action and describes no result.
 */
export class CoreStartWorkflowWorkflowActionType extends DatabaseWorkflowActionServiceType {
  static getType() {
    return 'start_workflow'
  }

  getOrder() {
    return 70
  }

  get serviceType() {
    return this.app.$registry.get(
      'service',
      CoreStartWorkflowServiceType.getType()
    )
  }

  get producesResult() {
    return false
  }

  getDataSchema() {
    return null
  }

  /**
   * Trashing the automation leaves the id behind; the shared service type
   * does not report a workflow it cannot find, nor one a click cannot run
   * yet because it is unpublished or not live.
   */
  getErrorMessage(workflowAction, applicationContext) {
    const inherited = super.getErrorMessage(workflowAction, applicationContext)
    if (inherited) {
      return inherited
    }

    const workflowId = workflowAction.service?.workflow_id
    const workspace = applicationContext?.workspace
    // An empty store looks like a missing workflow until applications, which
    // carry their workflows, have loaded.
    if (
      !workflowId ||
      !workspace?.id ||
      !this.app.$store.getters['application/isLoaded']
    ) {
      return null
    }

    const workflow = this.serviceType.getWorkflow(workflowId, workspace)

    // Applications are filtered by what the caller may read, so a deleted
    // workflow and one behind a role look the same; the copy says "not found".
    if (!workflow) {
      return this.app.$i18n.t('databaseWorkflowActionType.startWorkflowMissing')
    }
    if (!workflow.published_on) {
      return this.app.$i18n.t(
        'databaseWorkflowActionType.startWorkflowUnpublished'
      )
    }
    if (workflow.state !== WORKFLOW_STATES.LIVE) {
      return this.app.$i18n.t('databaseWorkflowActionType.startWorkflowNotLive')
    }
    return null
  }
}

export class GoogleGmailSendEmailWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_gmail_send_email'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-mail'
  }
  get name() {
    return this.app.$i18n.t('googleGmail.name')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleGmailSendEmailServiceType.getType()
    )
  }
  get serviceFormProps() {
    return { allowIntegrationEditing: true }
  }
  get needsIntegration() {
    return true
  }
  /** Expose message references to formulas before a service instance exists. */
  get baselineDataSchema() {
    return {
      type: 'object',
      properties: {
        id: {
          type: 'string',
          title: this.app.$i18n.t('googleGmail.messageId'),
        },
        threadId: {
          type: 'string',
          title: this.app.$i18n.t('googleGmail.threadId'),
        },
      },
    }
  }
}

export class GoogleSheetsCreateSpreadsheetWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_create_spreadsheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_create_spreadsheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsCreateSpreadsheetServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsCreateWorksheetWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_create_worksheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_create_worksheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsCreateWorksheetServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsRenameWorksheetWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_rename_worksheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_rename_worksheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsRenameWorksheetServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsDeleteWorksheetWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_delete_worksheet'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_delete_worksheet')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsDeleteWorksheetServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsAppendRowsWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_append_rows'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_append_rows')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsAppendRowsServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsUpdateRangeWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_update_range'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_update_range')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsUpdateRangeServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsBatchUpdateValuesWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_batch_update_values'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_batch_update_values')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsBatchUpdateValuesServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsClearRangeWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_clear_range'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_clear_range')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsClearRangeServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsInsertRowsWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_insert_rows'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_insert_rows')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsInsertRowsServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}

export class GoogleSheetsDeleteRowsWorkflowActionType extends DatabaseExternalWorkflowActionType {
  static getType() {
    return 'google_sheets_delete_rows'
  }
  isEnabled() {
    return this.serviceType.integrationType.isEnabled()
  }
  getOrder() {
    return 65
  }
  get icon() {
    return 'iconoir-table'
  }
  get name() {
    return this.app.$i18n.t('googleSheets.google_sheets_delete_rows')
  }
  get serviceType() {
    return this.app.$registry.get(
      'service',
      GoogleSheetsDeleteRowsServiceType.getType()
    )
  }
  get needsIntegration() {
    return true
  }
  /** Expose Sheets results before a service instance exists. */
  get baselineDataSchema() {
    return googleSheetsWriteSchema(this.getType())
  }
}
