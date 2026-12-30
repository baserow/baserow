import {
  MAX_SCROLL_HEIGHT,
  scrollWindow,
} from '@baserow/modules/core/utils/nodeExplorerLayout'

describe('explorer scroll window', () => {
  const height = MAX_SCROLL_HEIGHT * 5
  const viewport = 360
  const limit = MAX_SCROLL_HEIGHT - viewport

  test.each([
    [limit - viewport, 24],
    [viewport, -24],
  ])('recenters near %i without skipping any rows', (top, delta) => {
    const previous = { top, offset: MAX_SCROLL_HEIGHT }
    const next = scrollWindow(height, viewport, previous, top + delta)
    expect(next.top).toBeGreaterThan(viewport)
    expect(next.top).toBeLessThan(limit - viewport)
    expect(next.offset + next.top).toBe(previous.offset + top + delta)
    expect(scrollWindow(height, viewport, next, next.top)).toEqual(next)
  })

  test('a scrollbar jump preserves the relative position in the full tree', () => {
    const next = scrollWindow(
      height,
      viewport,
      { top: 0, offset: 0 },
      limit / 2
    )
    expect(next.offset + next.top).toBe((height - viewport) / 2)
  })
})
