import { createYouTubePlayer } from '@baserow/modules/core/utils/youtube'

describe('createYouTubePlayer', () => {
  let ready = null

  beforeEach(() => {
    window.YT = {
      PlayerState: { ENDED: 0 },
      Player: vi.fn(function (element, { events }) {
        ready = () => {
          this.playVideo = vi.fn()
          this.loadVideoById = vi.fn()
          events.onReady({ target: this })
        }
      }),
    }
  })

  afterEach(() => {
    delete window.YT
  })

  test('resolves once the player can be controlled', async () => {
    let player = null
    const creating = createYouTubePlayer(
      document.createElement('div'),
      'abc',
      vi.fn()
    )
    creating.then((created) => (player = created))
    await new Promise((resolve) => setTimeout(resolve))

    expect(player).toBe(null)

    ready()
    await creating

    expect(player.loadVideoById).toBeTypeOf('function')
    expect(player.playVideo).toHaveBeenCalled()
  })
})
