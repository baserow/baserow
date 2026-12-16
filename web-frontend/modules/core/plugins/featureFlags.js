import { useRuntimeConfig } from '#imports'

const FF_ENABLE_ALL = '*'
export const FF_GOOGLE_INTEGRATION = 'google-integration'
export const FF_MICROSOFT_INTEGRATION = 'microsoft-integration'
export const FF_BUILDER_PAGE_MODAL = 'builder-page-modal'

function getFeatureFlags(env) {
  return (env.FEATURE_FLAGS || '')
    .split(',')
    .map((flag) => flag.trim().toLowerCase())
}

export function featureFlagIsEnabled(
  featureFlags,
  flag,
  store,
  instanceOnly = false
) {
  const name = flag.toLowerCase()
  if (featureFlags.includes(FF_ENABLE_ALL) || featureFlags.includes(name)) {
    return true
  }
  if (instanceOnly) return false
  // Sign-out keeps the last user's additional data in the store.
  if (!store.getters['auth/isAuthenticated']) {
    return false
  }
  const userFlags = store.getters['auth/getAdditionalUserData'].feature_flags
  return Boolean(userFlags?.includes(name))
}

export default defineNuxtPlugin({
  name: 'feature-flags',
  dependsOn: ['create-store'],
  setup(nuxtApp) {
    const runtimeConfig = useRuntimeConfig()
    const featureFlagsValue = runtimeConfig.public.featureFlags
    const FEATURE_FLAGS = getFeatureFlags({
      ...runtimeConfig.public,
      FEATURE_FLAGS: featureFlagsValue,
    })

    return {
      provide: {
        featureFlagIsEnabled: (flag, { instanceOnly = false } = {}) =>
          featureFlagIsEnabled(
            FEATURE_FLAGS,
            flag,
            nuxtApp.$store,
            instanceOnly
          ),
      },
    }
  },
})
