import { useRuntimeConfig, useAppConfig, useRouter } from '#imports'
import { makeFakeTransport } from './modules/core/utils/sentryFakeTransport'
import {
  SILENCED_ERROR_PATTERNS,
  filterAndRedactEvent,
} from './modules/core/utils/sentryErrors'
import { mergeSentryConfig } from './modules/core/utils/sentryConfig'
import {
  addReplayOutsidePrivateLinks,
  redactPrivateLinks,
} from './modules/core/utils/templatePrivateLink'
import { dropRouteParams } from './modules/core/utils/sentryTransactions'
import {
  getReplayOptions,
  isPublishedSite,
} from './modules/core/utils/publishedSite'
import * as Sentry from '@sentry/nuxt'

const config = useRuntimeConfig()
const appConfig = useAppConfig()
const dsn =
  config.public.sentryDsn === 'fake'
    ? 'https://fake@localhost/1'
    : config.public.sentryDsn
const isDev = import.meta.dev && config.public.sentryDsn === 'fake'

if (dsn && dsn !== '') {
  const defaultConfig = {
    dsn,
    release: `baserow-web-frontend@${config.public.version}`,
    environment: config.public.sentryEnvironment || 'production',
    ignoreErrors: SILENCED_ERROR_PATTERNS,
    integrations: [
      Sentry.browserTracingIntegration({
        router: useRouter(),
      }),
    ],
    // Sample rate for performance tracing, configurable via the
    // SENTRY_TRACES_SAMPLE_RATE env var (shared with the backend).
    tracesSampleRate: parseFloat(config.public.sentryTracesSampleRate) || 0,
    replaysSessionSampleRate: 0,
    // Sample rate for saving a session replay on error, configurable via the
    // SENTRY_REPLAYS_ON_ERROR_SAMPLE_RATE env var to cap replay volume.
    replaysOnErrorSampleRate:
      parseFloat(config.public.sentryReplaysOnErrorSampleRate) || 0,
    ...(isDev ? { transport: makeFakeTransport } : {}),
    beforeSend(event, hint) {
      const kept = filterAndRedactEvent(event, hint)
      if (isDev && kept) {
        console.error('[Sentry captured error]', `${hint?.originalException}`)
        return null
      }
      return kept
    },
    beforeSendTransaction: (event) =>
      redactPrivateLinks(dropRouteParams(event)),
  }

  const finalConfig = mergeSentryConfig(defaultConfig, appConfig.sentry?.config)

  Sentry.init(finalConfig)

  // Session replay is large, so it's only downloaded when replays are recorded,
  // and loaded after init so that it doesn't block the page.
  if (finalConfig.replaysOnErrorSampleRate > 0) {
    addReplayOutsidePrivateLinks({
      router: useRouter(),
      loadReplayIntegration: () =>
        import('@sentry/replay').then((module) => module.replayIntegration),
      addIntegration: Sentry.addIntegration,
      replayOptions: getReplayOptions({
        publishedSite: isPublishedSite(window.location.hostname, config.public),
      }),
    })
  }
}
