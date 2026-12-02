const LIST_OPTIONS = ['integrations', 'ignoreErrors', 'denyUrls']
const HOOK_OPTIONS = ['beforeSend', 'beforeSendTransaction']

const chainHooks = (first, second) =>
  first && second
    ? (event, hint) => {
        const kept = first(event, hint)
        return kept && second(kept, hint)
      }
    : first || second

/**
 * Merges the Sentry config of the app config into the default one of Baserow.
 * Lists are joined and hooks run the default one first, so the app config can add
 * filters but can't skip the ones of Baserow, like the redaction of private links.
 */
export const mergeSentryConfig = (defaultConfig, userConfig = {}) => {
  const merged = { ...defaultConfig, ...userConfig }
  for (const key of LIST_OPTIONS) {
    merged[key] = [...(defaultConfig[key] || []), ...(userConfig[key] || [])]
  }
  for (const key of HOOK_OPTIONS) {
    merged[key] = chainHooks(defaultConfig[key], userConfig[key])
  }
  return merged
}
