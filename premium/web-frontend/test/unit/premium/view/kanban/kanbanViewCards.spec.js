import KanbanView from '@baserow_premium/components/views/kanban/KanbanView.vue'
import KanbanViewStack from '@baserow_premium/components/views/kanban/KanbanViewStack.vue'
import { PremiumTestApp } from '@baserow_premium_test/helpers/premiumTestApp'
import InfiniteScroll from '@baserow/modules/core/components/helpers/InfiniteScroll.vue'
import flushPromises from 'flush-promises'

describe('KanbanView cards by keyboard', () => {
  let testApp = null
  const originalClientHeight = InfiniteScroll.methods.clientHeight

  beforeEach(() => {
    testApp = new PremiumTestApp()
    testApp.giveCurrentUserGlobalPremiumFeatures()
    InfiniteScroll.methods.clientHeight = vi.fn().mockReturnValue(200)
  })

  afterEach(async () => {
    InfiniteScroll.methods.clientHeight = originalClientHeight
    await testApp.afterEach()
  })

  const option = { id: 1, value: 'Blue', color: 'blue' }
  const fieldOptions = { 1: { hidden: false, order: 0 } }
  const rows = Array.from({ length: 12 }, (_, i) => ({
    id: 101 + i,
    order: `${i + 1}.00`,
    field_1: `row ${i + 1}`,
    field_2: option,
  }))
  const stacks = (results) => ({
    null: { count: 0, results: [] },
    1: { count: rows.length, results },
  })

  const mountKanban = async () => {
    const { mockServer, store } = testApp
    const table = mockServer.createTable()
    const { application } = await mockServer.createAppAndWorkspace(table)
    const view = mockServer.createKanbanView(application, table, {
      singleSelectFieldId: 2,
    })
    mockServer.createFields(application, table, [
      { id: 1, name: 'Name', order: 0, type: 'text', primary: true },
      {
        id: 2,
        name: 'Options',
        order: 1,
        type: 'single_select',
        primary: false,
        select_options: [option],
      },
    ])
    await store.dispatch('field/fetchAll', { table })
    mockServer.thereAreRowsInKanbanView(fieldOptions, stacks(rows.slice(0, 6)))
    await store.dispatch('page/view/kanban/fetchInitial', {
      kanbanId: 5,
      singleSelectFieldId: 2,
    })
    mockServer.thereAreRowsInKanbanView(fieldOptions, stacks(rows.slice(6)))
    return await testApp.mount(KanbanView, {
      props: {
        view,
        database: { ...application, tables: [table] },
        table,
        fields: store.getters['field/getAll'],
        readOnly: false,
        storePrefix: 'page/',
      },
    })
  }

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
  const shownCards = (wrapper) =>
    wrapper
      .findAll('.kanban-view__stack-card')
      .filter((card) => card.element.style.display !== 'none')

  test('Tab reaches every card of a stack in row order, both ways, and the focused card opens its row', async () => {
    const wrapper = await mountKanban()
    shownCards(wrapper)[0].find('button').element.focus()

    const walked = [focusedCardText()]
    for (let i = 1; i < rows.length; i++) {
      await pressTab(false)
      walked.push(focusedCardText())
    }
    for (let i = 1; i < rows.length; i++) {
      await pressTab(true)
      walked.push(focusedCardText())
    }

    const names = rows.map((row) => row.field_1)
    expect(walked).toEqual([...names, ...names.slice(0, -1).reverse()])

    document.activeElement.click()
    await flushPromises()
    expect(wrapper.emitted('selected-row').map(([row]) => row.id)).toEqual([
      101,
    ])
  })

  test('after a scroll or a drag the cards keep on-screen order and no card holds the focus for another row', async () => {
    const wrapper = await mountKanban()
    shownCards(wrapper)[0].find('button').element.focus()

    const stack = wrapper.findAllComponents(KanbanViewStack)[1]
    const scroll = stack.vm.$refs.scroll.$el
    scroll.scrollTop = stack.vm.cardHeight * 2
    scroll.dispatchEvent(new Event('scroll'))
    await flushPromises()

    expect(focusedCardText()).toBeUndefined()
    const expectOnScreenOrder = () => {
      const shown = shownCards(stack).map((card) =>
        card.find('.card__field-value').text()
      )
      expect(shown).toEqual(
        stack.vm.stack.results
          .slice(2, 2 + shown.length)
          .map((row) => row.field_1)
      )
    }
    expectOnScreenOrder()

    const row = stack.vm.stack.results[2]
    await testApp.store.dispatch('page/view/kanban/startRowDrag', { row })
    await testApp.store.dispatch('page/view/kanban/forceMoveRowTo', {
      row,
      targetStackId: 'null',
      targetIndex: 0,
    })
    await flushPromises()
    testApp.store.commit('page/view/kanban/STOP_ROW_DRAG', { row })
    await flushPromises()
    expectOnScreenOrder()
  })

  const focusLastLoadedCard = async () => {
    const wrapper = await mountKanban()
    const answers = []
    testApp.mock
      .onGet(/views\/kanban\/.+/)
      .reply(() => new Promise((resolve) => answers.push(resolve)))
    shownCards(wrapper)[0].find('button').element.focus()
    for (let i = 1; i < 6; i++) {
      await pressTab(false)
    }
    expect(focusedCardText()).toBe('row 6')
    const { vm } = wrapper.findAllComponents(KanbanViewStack)[1]
    return { wrapper, vm, answers }
  }
  const nextPage = [
    200,
    {
      field_options: fieldOptions,
      rows_metadata: {},
      rows: stacks(rows.slice(6)),
    },
  ]

  test('Tab waits for a page that is already loading and moves one card', async () => {
    const { vm, answers } = await focusLastLoadedCard()
    vm.fetch('scroll')
    await pressTab(false)
    await pressTab(false)
    expect(answers).toHaveLength(1)

    answers[0](nextPage)
    await flushPromises()
    expect(focusedCardText()).toBe('row 7')
  })

  test('Tab still moves on when a row is added above while the page loads', async () => {
    const { wrapper, answers } = await focusLastLoadedCard()
    await pressTab(false)
    await testApp.store.dispatch('page/view/kanban/createdNewRow', {
      view: wrapper.props('view'),
      fields: wrapper.props('fields'),
      values: { ...rows[0], id: 99, order: '0.50' },
    })
    await flushPromises()

    answers[0](nextPage)
    await flushPromises()
    expect(focusedCardText()).toBe('row 7')
  })

  test('Tab does not take back a focus that moved elsewhere while the page loads', async () => {
    const { wrapper, answers } = await focusLastLoadedCard()
    await pressTab(false)
    shownCards(wrapper)[0].find('button').element.focus()
    const elsewhere = focusedCardText()

    answers[0](nextPage)
    await flushPromises()
    expect(focusedCardText()).toBe(elsewhere)
  })

  test('closing the view while Tab waits for the page raises no error', async () => {
    const { wrapper, vm, answers } = await focusLastLoadedCard()
    const moved = vm.focusNeighbourCard({
      row: vm.stack.results[5],
      event: new KeyboardEvent('keydown', { key: 'Tab' }),
    })
    await flushPromises()
    wrapper.unmount()

    answers[0](nextPage)
    await expect(moved).resolves.toBeUndefined()
  })

  test('Tab is left to the browser after the page failed to load', async () => {
    testApp.dontFailOnErrorResponses()
    const { answers } = await focusLastLoadedCard()
    expect((await pressTab(false)).defaultPrevented).toBe(true)
    answers[0]([500, {}])
    await flushPromises()

    expect(focusedCardText()).toBe('row 6')
    expect((await pressTab(false)).defaultPrevented).toBe(false)
  })
})
