# Product analytics with PostHog

This doc explains how to send product analytics events from Baserow to PostHog,
and the rules every event follows. It uses the database button field as the
example, because it uses every pattern described here.

PostHog is only enabled when `POSTHOG_ENABLED` is set. Without it, nothing is
sent.

## What an event may contain

Every property is an id, a type, a count, a boolean, an outcome or a duration.
An event never contains:

- names, titles, slugs, URLs or formulas
- row data, form values, or what an action or a request returned
- anything about a published-site visitor or app user: their id, email, IP
  address, user agent, referrer, page URL or session

PostHog's GeoIP lookup is turned off for backend events, because the location
would be the server's.

## Events from actions

Every `ActionType` already sends an event named after its `type` when it is done
(not undone or redone), once the transaction commits. See
`capture_event_action_done` in `baserow/core/posthog.py`. To add properties,
list the `Params` fields to send in `analytics_params`:

```python
class CreateWidgetActionType(UndoableActionType):
    type = "create_widget"
    analytics_params = ["dashboard_id", "widget_id", "widget_type"]
```

Set `capture_analytics_event = False` on an action type that should send
nothing. Never rename an existing event: dashboards in PostHog read them.

## Events at runtime

Something that isn't an action, like a click on a button field or a workflow
run, sends a signal that a receiver turns into an event. The module that owns
it keeps the three parts:

1. `signals.py` defines an `ObservingSignal`. The code sends it with
   `send_robust`, once per run, with the outcome and the duration. See
   `button_field_dispatched` in `contrib/database/workflow_actions/signals.py`.
2. `receivers.py` turns the signal into one PostHog event. See
   `capture_button_field_dispatched` in
   `contrib/database/workflow_actions/receivers.py`.
3. `telemetry.py` records the same signal as OpenTelemetry counters and
   histograms. Metric attributes never contain ids, which would create one
   series per object. Histograms use `DURATION_BUCKETS_MS`, and an exception
   maps to an outcome with `common_outcome_for`, both from
   `baserow/core/telemetry/dispatch.py`. A module checks its own exceptions
   first, and its own outcome enum holds every value of `DispatchOutcome`.

## Who an event is attributed to

- A member's event uses `capture_user_event`, which sends it as that member.
- An event about an application uses `capture_application_event`. It sends the
  event as the member who caused it, and otherwise without a person profile
  under an id like `builder_1`, which the caller can replace (for instance with
  `automation_workflow_1`). Use it for published-site visitors, automation runs
  and triggers. A published copy, like a published builder or the automation
  of a published workflow, is replaced by the application it was published
  from, so its events carry the editor's application id and workspace.
- `capture_event_without_person` is the lower-level helper both use for events
  no person did.

When the event is about a change that can still roll back, send it once the
transaction commits, with `transaction.on_commit(..., robust=True)`, as
`capture_event_action_done` does.

A published-site visitor or app user never becomes a PostHog person.

## Events from the browser

Only send an event from the frontend for something the server never sees, like
an action that runs in the browser. Use `captureEvent` from
`modules/core/utils/analytics.js`, which never throws:

```js
import { captureEvent } from '@baserow/modules/core/utils/analytics'

const { $posthog } = useNuxtApp()
captureEvent($posthog, 'builder_client_action', { action_type: type })
```

Published sites have no `$posthog`, only anonymous page views, so add no
tracking there. Track a published-site action on the backend.

## Testing

The `posthog_events` fixture enables PostHog and collects the events instead of
sending them. Assert the exact property keys, so a new property can't be sent
without a test naming it:

```python
def test_publish_sends_an_event(posthog_events, data_fixture):
    ...
    event = posthog_events.one("builder_published")
    assert not event.has_person
    event.assert_property_keys(["builder_id", "page_count", ...])
```

Wrap the code in `django_capture_on_commit_callbacks(execute=True)` when the
event is sent on commit. Outside pytest fixtures, use `collect_posthog_events` from
`baserow/test_utils/posthog.py`.
