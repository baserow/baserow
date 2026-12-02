import { describe, expect, test, vi } from 'vitest'
import {
  BrowserClient,
  createTransport,
  defaultStackParser,
  eventFiltersIntegration,
} from '@sentry/browser'

import { mergeSentryConfig } from '@baserow/modules/core/utils/sentryConfig'
import {
  SILENCED_ERROR_PATTERNS,
  filterAndRedactEvent,
} from '@baserow/modules/core/utils/sentryErrors'

const TOKEN = 'a'.repeat(64)

// Shaped like the config the SaaS plugin passes through the app config.
const saasConfig = (beforeSend) => ({
  release: 'saas@1.0.0',
  ignoreErrors: ['ResizeObserver loop limit exceeded'],
  denyUrls: [/extensions\//i],
  beforeSend,
})

const startClient = (userConfig) => {
  const sent = []
  const config = mergeSentryConfig(
    { ignoreErrors: SILENCED_ERROR_PATTERNS, beforeSend: filterAndRedactEvent },
    userConfig
  )
  const client = new BrowserClient({
    ...config,
    dsn: 'https://key@localhost/1',
    stackParser: defaultStackParser,
    integrations: [eventFiltersIntegration()],
    transport: (options) =>
      createTransport(options, (request) => {
        sent.push(String(request.body))
        return Promise.resolve({ statusCode: 200 })
      }),
  })
  client.init()
  return { client, sent }
}

const exceptionEvent = (value) => ({
  exception: { values: [{ type: 'UnhandledRejection', value }] },
})

describe('mergeSentryConfig', () => {
  test('keeps the ignored errors of Baserow next to the ones of the app config', async () => {
    const { client, sent } = startClient(saasConfig((event) => event))

    client.captureEvent(
      exceptionEvent(
        'Non-Error promise rejection captured with value: Object Not Found Matching Id:1, MethodName:update, ParamCount:4'
      )
    )
    client.captureEvent(exceptionEvent('ResizeObserver loop limit exceeded'))
    client.captureEvent(exceptionEvent('A real error'))
    await client.flush()

    expect(sent).toHaveLength(1)
    expect(sent[0]).toContain('A real error')
  })

  test('runs the beforeSend of Baserow before the one of the app config', async () => {
    const userBeforeSend = vi.fn((event) => event)
    const { client, sent } = startClient(saasConfig(userBeforeSend))
    const url = `https://baserow.io/template/secret-slug/private-link/${TOKEN}`

    const networkError = Object.assign(new Error('Network Error'), {
      name: 'AxiosError',
    })
    client.captureException(networkError, { originalException: networkError })
    client.captureEvent({ message: 'boom', request: { url } })
    await client.flush()

    expect(sent).toHaveLength(1)
    expect(sent[0]).not.toContain(TOKEN)
    expect(sent[0]).not.toContain('secret-slug')
    expect(userBeforeSend).toHaveBeenCalledTimes(1)
    expect(userBeforeSend.mock.calls[0][0].request.url).toBe(
      'https://baserow.io/template/[redacted]/private-link/[redacted]'
    )
  })
})
