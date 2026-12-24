import { TestApp } from '@baserow/test/helpers/testApp'
import GalleryView from '@baserow/modules/database/components/view/gallery/GalleryView'
import flushPromises from 'flush-promises'

describe('GalleryView cards by keyboard', () => {
  let testApp = null
  let clientHeight = null

  beforeEach(() => {
    testApp = new TestApp()
    clientHeight = vi
      .spyOn(HTMLElement.prototype, 'clientHeight', 'get')
      .mockReturnValue(300)
  })

  afterEach(async () => {
    clientHeight.mockRestore()
    await testApp.afterEach()
  })

  const rows = Array.from({ length: 30 }, (_, i) => ({
    id: 101 + i,
    order: `${i + 1}.00`,
    field_1: `row ${i + 1}`,
  }))
  const page = (offset, limit) => [
    200,
    {
      count: rows.length,
      results: rows.slice(offset, offset + limit),
      field_options: { 1: { hidden: false, order: 0 } },
    },
  ]

  const focusedCardText = () =>
    document.activeElement
      .closest('.card')
      ?.querySelector('.card__field-value')
      .textContent.trim()
  const pressTab = async (shiftKey) => {
    const event = new KeyboardEvent('keydown', {
      key: 'Tab',
      shiftKey,
      bubbles: true,
      cancelable: true,
    })
    document.activeElement.dispatchEvent(event)
    await flushPromises()
    return event
  }

  /**
   * Loads only the first 10 rows and focuses the last of them. Later requests wait
   * for `answer`.
   */
  const focusLastLoadedCard = async () => {
    const { mockServer, store } = testApp
    const table = mockServer.createTable()
    const { application } = await mockServer.createAppAndWorkspace(table)
    const view = mockServer.createGalleryView(application, table, {})
    mockServer.createFields(application, table, [
      { id: 1, name: 'Name', order: 0, type: 'text', primary: true },
    ])
    await store.dispatch('field/fetchAll', { table })
    const fields = store.getters['field/getAll']

    const url = `/database/views/gallery/${view.id}/`
    testApp.mock.onGet(url).reply(...page(0, 10))
    await store.dispatch('page/view/gallery/fetchInitial', {
      viewId: view.id,
      fields,
    })
    const requests = []
    testApp.mock
      .onGet(url)
      .reply(
        ({ params }) =>
          new Promise((resolve) =>
            requests.push((loaded) =>
              resolve(
                page(+params.get('offset'), loaded ? +params.get('limit') : 0)
              )
            )
          )
      )
    const wrapper = await testApp.mount(GalleryView, {
      props: {
        database: application,
        table,
        view,
        fields,
        readOnly: false,
        storePrefix: 'page/',
      },
    })
    const answer = async (loaded = true) => {
      while (requests.length) {
        requests.shift()(loaded)
        await flushPromises()
      }
    }
    wrapper.find('.card button').element.focus()
    for (let i = 1; i < 10; i++) {
      await pressTab(false)
    }
    expect(focusedCardText()).toBe('row 10')
    return { wrapper, answer }
  }

  test.each([300, 130])(
    'Tab waits for a row that is still loading and moves one card, gallery %ipx high',
    async (height) => {
      clientHeight.mockReturnValue(height)
      const { answer } = await focusLastLoadedCard()
      await pressTab(false)
      document.body.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Control', bubbles: true })
      )
      expect((await pressTab(false)).defaultPrevented).toBe(true)
      await answer()
      expect(focusedCardText()).toBe('row 11')
    }
  )

  test.each([
    [
      'focuses another card',
      () => document.querySelector('.card button').focus(),
    ],
    [
      'clicks an empty spot',
      () => {
        document.body.dispatchEvent(new Event('pointerdown'))
        document.activeElement.blur()
      },
    ],
    [
      'scrolls away',
      ({ $refs: { scroll } }) => {
        scroll.dispatchEvent(new Event('wheel', { bubbles: true }))
        scroll.scrollTop = 0
        scroll.dispatchEvent(new Event('scroll'))
      },
    ],
    [
      'opens the row',
      () =>
        document.activeElement.dispatchEvent(
          new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })
        ),
    ],
    [
      'opens the row without a key or pointer press',
      () => document.activeElement.click(),
    ],
  ])(
    'Tab no longer moves on when the user %s while the row loads',
    async (_, act) => {
      const { wrapper, answer } = await focusLastLoadedCard()
      await pressTab(false)
      act(wrapper.vm)
      await flushPromises()
      const { scroll } = wrapper.vm.$refs
      const left = [focusedCardText(), scroll.scrollTop]
      await answer()
      expect([focusedCardText(), scroll.scrollTop]).toEqual(left)
    }
  )

  test('Tab is left to the browser when the row could not be loaded', async () => {
    const { answer } = await focusLastLoadedCard()
    await pressTab(false)
    await answer(false)
    expect(focusedCardText()).toBe('row 10')
    expect((await pressTab(false)).defaultPrevented).toBe(false)
  })
})
