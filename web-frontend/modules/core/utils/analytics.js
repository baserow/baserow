/**
 * Sends a PostHog event for something only the browser sees, like an editor
 * action that never reaches the server. Anything the server handles is captured
 * by the backend instead.
 *
 * The properties hold ids, types, counts, booleans and outcomes only: never names,
 * URLs, formulas, row or form data, or what an action returned.
 *
 * Published sites have no `$posthog`, so nothing is ever sent from them. A
 * failure is swallowed, because analytics must never stop what the user is doing.
 *
 * @param {object|undefined} posthog The app's `$posthog`, if PostHog is enabled.
 * @param {string} event The event type name.
 * @param {object} properties The event's properties.
 */
export const captureEvent = (posthog, event, properties = {}) => {
  try {
    posthog?.capture(event, properties)
  } catch {
    // Analytics must never break the action that sent it.
  }
}
