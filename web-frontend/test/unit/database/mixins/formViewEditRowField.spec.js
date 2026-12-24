import { afterEach, describe, expect, test, vi } from 'vitest'
import formViewEditRowField from '@baserow/modules/database/mixins/formViewEditRowField'

const { openPublicEditLink } = formViewEditRowField.methods

function context(post) {
  return {
    field: { id: 7 },
    row: { id: 3 },
    publicEditLinkKey: '7:3',
    $client: { post },
    $route: { params: { slug: 'view-slug' } },
    $store: {
      getters: { 'page/view/public/getAuthToken': 'token' },
      dispatch: vi.fn(),
    },
  }
}

describe('formViewEditRowField openPublicEditLink', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  test('opens the link the public view hands out in a new tab', async () => {
    const steps = []
    const tab = {
      set location(url) {
        steps.push(['location', url])
      },
      set opener(value) {
        steps.push(['opener', value])
      },
      close: vi.fn(),
    }
    vi.spyOn(window, 'open').mockReturnValue(tab)
    const post = vi.fn().mockResolvedValue({
      data: { url: 'https://baserow.test/form/slug/?edit_token=abc' },
    })

    await openPublicEditLink.call(context(post))

    expect(window.open).toHaveBeenCalledWith('', '_blank')
    expect(post).toHaveBeenCalledWith(
      '/database/views/view-slug/public/row-edit-link/',
      { field_id: 7, row_id: 3 },
      expect.objectContaining({ headers: expect.any(Object) })
    )
    // The opener is cleared, else a page the form redirects to could navigate
    // the public view. In this order, else a sandboxed iframe leaves a blank tab.
    expect(steps).toEqual([
      ['location', 'https://baserow.test/form/slug/?edit_token=abc'],
      ['opener', null],
    ])
    expect(tab.close).not.toHaveBeenCalled()
  })

  test('closes the tab when no link is given', async () => {
    const tab = { location: null, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(tab)
    const post = vi.fn().mockRejectedValue(new Error('not allowed'))

    await openPublicEditLink.call(context(post)).catch(() => {})

    expect(tab.close).toHaveBeenCalled()
    expect(tab.location).toBe(null)
  })

  test('tells the visitor when links were asked for too often', async () => {
    const tab = { location: null, close: vi.fn() }
    vi.spyOn(window, 'open').mockReturnValue(tab)
    const error = new Error('throttled')
    error.handler = { isTooManyRequests: () => true }
    const ctx = context(vi.fn().mockRejectedValue(error))
    ctx.$t = (key) => key

    await openPublicEditLink.call(ctx)

    expect(tab.close).toHaveBeenCalled()
    expect(ctx.$store.dispatch).toHaveBeenCalledWith('toast/error', {
      title: 'editRowLink.rateLimitedTitle',
      message: 'editRowLink.rateLimitedMessage',
    })
  })

  test('asks once while a link for the same cell is on its way', async () => {
    vi.spyOn(window, 'open').mockReturnValue({ close: vi.fn() })
    let resolve
    const post = vi.fn(() => new Promise((_resolve) => (resolve = _resolve)))
    const ctx = context(post)

    const first = openPublicEditLink.call(ctx)
    await openPublicEditLink.call(ctx)
    resolve({ data: { url: 'https://baserow.test/form/slug/' } })
    await first

    expect(post).toHaveBeenCalledTimes(1)
  })
})
