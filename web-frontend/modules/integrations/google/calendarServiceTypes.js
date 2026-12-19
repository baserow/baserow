import {
  ServiceType,
  WorkflowActionServiceTypeMixin,
} from '@baserow/modules/core/serviceTypes'
import GoogleCalendarServiceForm from '@baserow/modules/integrations/google/components/GoogleCalendarServiceForm'

export class GoogleCalendarServiceType extends WorkflowActionServiceTypeMixin(
  ServiceType
) {
  isDeactivatedReason() {
    return this.integrationType.isEnabled()
      ? null
      : this.app.$i18n.t('googleIntegration.featureDisabled')
  }
  get name() {
    return this.app.$i18n.t(`googleCalendar.${this.operation}`)
  }
  get description() {
    return this.app.$i18n.t('googleCalendar.description')
  }
  get operation() {
    return this.getType().replace('google_calendar_', '')
  }
  get icon() {
    return 'iconoir-calendar'
  }
  get integrationType() {
    return this.app.$registry.get('integration', 'google')
  }
  get formComponent() {
    return GoogleCalendarServiceForm
  }
  /** Use the server schema when available, including before database actions are saved. */
  getDataSchema(service) {
    if (service?.schema) return service.schema
    const event = {
      type: 'object',
      properties: Object.fromEntries(
        [
          'id',
          'summary',
          'description',
          'location',
          'status',
          'htmlLink',
          'recurringEventId',
        ].map((name) => [name, { type: 'string', title: name }])
      ),
    }
    const endpoint = {
      type: 'object',
      properties: Object.fromEntries(
        ['date', 'dateTime', 'timeZone'].map((name) => [
          name,
          { type: 'string', title: name },
        ])
      ),
    }
    event.properties.start = endpoint
    event.properties.end = endpoint
    event.properties.attendees = {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          email: { type: 'string', title: 'Email' },
        },
      },
    }
    if (this.operation.startsWith('list_')) {
      const item =
        this.operation === 'list_events'
          ? event
          : {
              type: 'object',
              properties: Object.fromEntries(
                ['id', 'summary', 'description', 'timeZone', 'accessRole'].map(
                  (name) => [name, { type: 'string', title: name }]
                )
              ),
            }
      return {
        type: 'object',
        properties: {
          items: { type: 'array', title: 'Items', items: item },
          nextPageToken: { type: 'string', title: 'Next page token' },
        },
      }
    }
    if (this.operation === 'delete_event')
      return {
        type: 'object',
        properties: {
          id: { type: 'string', title: 'Event ID' },
          deleted: { type: 'boolean', title: 'Deleted' },
        },
      }
    return event
  }
  /** Expose only formulas supported by this operation. */
  get formulaFields() {
    const fields = this.operation === 'list_calendars' ? [] : ['calendar_id']
    if (['get_event', 'update_event', 'delete_event'].includes(this.operation))
      fields.push('event_id')
    if (['create_event', 'update_event'].includes(this.operation)) {
      fields.push(
        'summary',
        'description',
        'start',
        'end',
        'time_zone',
        'location',
        'attendees',
        'recurrence'
      )
    }
    if (this.operation === 'list_events') fields.push('time_min', 'time_max')
    if (this.operation.startsWith('list_')) fields.push('page_token')
    return fields
  }
  getErrorMessage({ service }) {
    if (!service) return null
    const disabledReason = this.isDeactivatedReason()
    if (disabledReason) return disabledReason
    if (!service.integration_id)
      return this.app.$i18n.t('googleCalendar.integrationRequired')
    return super.getErrorMessage({ service })
  }
}

export class GoogleCalendarCreateEventServiceType extends GoogleCalendarServiceType {
  static getType() {
    return 'google_calendar_create_event'
  }
}
export class GoogleCalendarGetEventServiceType extends GoogleCalendarServiceType {
  static getType() {
    return 'google_calendar_get_event'
  }
}
export class GoogleCalendarUpdateEventServiceType extends GoogleCalendarServiceType {
  static getType() {
    return 'google_calendar_update_event'
  }
}
export class GoogleCalendarDeleteEventServiceType extends GoogleCalendarServiceType {
  static getType() {
    return 'google_calendar_delete_event'
  }
}
export class GoogleCalendarListEventsServiceType extends GoogleCalendarServiceType {
  static getType() {
    return 'google_calendar_list_events'
  }
}
export class GoogleCalendarListCalendarsServiceType extends GoogleCalendarServiceType {
  static getType() {
    return 'google_calendar_list_calendars'
  }
}
