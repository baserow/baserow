/**
 * Constants related to Visibility and Roles
 */
export const VISIBILITY_ALL = 'all'
export const VISIBILITY_NOT_LOGGED = 'not-logged'
export const VISIBILITY_LOGGED_IN = 'logged-in'
export const ROLE_TYPE_ALLOW_ALL = 'allow_all'
export const ROLE_TYPE_ALLOW_EXCEPT = 'allow_all_except'
export const ROLE_TYPE_DISALLOW_EXCEPT = 'disallow_all_except'
export const DEFAULT_USER_ROLE_PREFIX = '__user_source_'

/**
 * Describes the data available to a formula relative to its target element.
 *
 * This is intentionally a compound object so data providers can interpret the
 * options that apply to their data, including whether they can read the target
 * element, its descendants, or its schema properties. A scope can also limit
 * form data to the form elements placed before the target in page order.
 */
const DEFAULT_DATA_SCOPE = {
  includeTargetElement: false,
  includeTargetDescendants: false,
  includeTargetSchemaProperties: false,
  onlyPrecedingFormData: false,
}

export const DATA_SCOPES = {
  EXCLUDE_TARGET_SUBTREE: { ...DEFAULT_DATA_SCOPE },
  INCLUDE_TARGET_FORM_DATA: {
    ...DEFAULT_DATA_SCOPE,
    includeTargetDescendants: true,
  },
  INCLUDE_TARGET_ELEMENT: {
    ...DEFAULT_DATA_SCOPE,
    includeTargetElement: true,
    includeTargetDescendants: true,
    includeTargetSchemaProperties: true,
  },
  INCLUDE_TARGET_DATA_SOURCE: {
    ...DEFAULT_DATA_SCOPE,
    includeTargetElement: true,
    includeTargetDescendants: true,
  },
  // For a form element's own formulas (label, default value, ...): they read
  // only the form elements placed before it, so two defaults can't read each
  // other.
  PRECEDING_FORM_DATA: {
    ...DEFAULT_DATA_SCOPE,
    onlyPrecedingFormData: true,
  },
}

/**
 * Parts of the URLs that serve an application's custom JavaScript, in Preview
 * and on a published site. Errors thrown by that code are the application
 * author's, so Sentry doesn't report them. These are matched as substrings
 * because Nuxt serialises the app config as JSON, which drops regular
 * expressions.
 */
export const AUTHOR_CODE_SENTRY_DENY_URLS = [
  '/custom-code/js/',
  '/api/custom_code/',
]
