import { TestApp, UIHelpers } from '@baserow/test/helpers/testApp'
import flushPromises from 'flush-promises'
import { mount } from '@vue/test-utils'
import LiveRegion from '@baserow/modules/core/components/LiveRegion'

import Table from '@baserow/modules/database/pages/table'
import TableComponent from '@baserow/modules/database/components/table/Table'
import { RefreshCancelledError } from '@baserow/modules/core/errors'
import { registerRealtimeEvents } from '@baserow/modules/database/realtime'
import { test, vi } from 'vitest'

describe('Table Component Tests', () => {
  let testApp = null
  let mockServer = null

  beforeEach(() => {
    testApp = new TestApp()
    mockServer = testApp.mockServer
  })

  afterEach(async () => await testApp.afterEach())

  test('Adding a row to a table increases the row count', async () => {
    const { application, table, gridView } =
      await givenASingleSimpleTableInTheServer()

    const tableComponent = await testApp.mount(Table, {
      route: `/database/${application.id}/table/${table.id}/${gridView.id}?token=fake`,
    })

    expect(tableComponent.html()).toMatchSnapshot()

    mockServer.creatingRowsInTableReturns(table, {
      items: [
        {
          id: 2,
          order: '2.00000000000000000000',
          field_1: '',
          field_2: '',
          field_3: '',
          field_4: false,
        },
      ],
    })

    const button = tableComponent.find('.grid-view__add-row')
    await button.trigger('click')

    await flushPromises()

    expect(tableComponent.html()).toMatchSnapshot()
  })

  test('only the final search announces, including zero results', async () => {
    const { gridView, tableComponent } = await givenAMountedTable()
    const region = mount(LiveRegion)
    try {
      expect(region.text()).toBe('')
      mockServer.resetMockEndpoints()
      const requests = []
      mockServer.mock
        .onGet(`/database/views/grid/${gridView.id}/`)
        .reply(({ params }) => {
          requests.push(params.get('search'))
          return [200, { count: 0, results: [] }]
        })
      await tableComponent.get('i.header__search-icon').trigger('click')
      const input = () =>
        tableComponent.get(
          'input[placeholder*="viewSearchContext.searchInRows"]'
        )
      await input().setValue('m')
      await input().setValue('missing')
      expect(region.text()).toBe('')
      await vi.waitFor(() => {
        expect(requests[0]).toBe('missing')
        expect(region.get('[role=status]').text()).toBe(
          'viewSearchContext.results - 0'
        )
      })
      expect(new Set(requests)).toEqual(new Set(['missing']))
    } finally {
      region.unmount()
    }
  })

  test('announces a filter result only after a user-initiated refresh', async () => {
    const { gridView, tableComponent } = await givenAMountedTable()
    const region = mount(LiveRegion)
    try {
      const { resolveFirstCount } = setupGridRefreshMocks(gridView)
      const table = tableComponent.getComponent({ name: 'Table' })
      const refresh = table.vm.refresh({})
      await flushPromises()
      resolveFirstCount()
      await refresh
      expect(region.text()).toBe('')

      table.getComponent({ name: 'ViewFilter' }).vm.$emit('changed')
      await vi.waitFor(() => {
        expect(region.get('[role=status]').text()).toBe(
          'viewFilter.results - 1'
        )
      })
    } finally {
      region.unmount()
    }
  })

  test.each([
    ['search', 'viewSearchContext.results - 1'],
    ['filter', 'viewFilter.results - 1'],
  ])(
    'a replacement refresh announces the pending %s once',
    async (action, message) => {
      const { gridView, tableComponent } = await givenAMountedTable()
      const region = mount(LiveRegion)
      try {
        const { resolveFirstCount, getRequestCount } =
          setupGridRefreshMocks(gridView)
        const table = tableComponent.getComponent({ name: 'Table' })
        if (action === 'search') {
          await tableComponent.get('i.header__search-icon').trigger('click')
          await tableComponent
            .get('input[placeholder*="viewSearchContext.searchInRows"]')
            .setValue('name')
        } else {
          table.getComponent({ name: 'ViewFilter' }).vm.$emit('changed')
        }
        await vi.waitFor(() => expect(getRequestCount()).toBe(1))
        const replacement = table.vm.refresh({})
        expect(region.text()).toBe('')
        resolveFirstCount()
        await replacement
        await vi.waitFor(() =>
          expect(region.get('[role=status]').text()).toBe(message)
        )
        await table.vm.refresh({})
        await flushPromises()
        // Repeating a message first empties the status. A later background refresh must leave it alone.
        expect(region.text()).toBe(message)
      } finally {
        region.unmount()
      }
    }
  )

  test('Searching for a cells value highlights it', async () => {
    const { application, table, gridView } =
      await givenASingleSimpleTableInTheServer()

    mockServer.mock.onGet(`/database/field-rules/${table.id}/`).reply(200, [])

    const tableComponent = await testApp.mount(Table, {
      route: `/database/${application.id}/table/${table.id}/${gridView.id}?token=fake`,
    })

    mockServer.resetMockEndpoints()
    mockServer.nextSearchForTermWillReturn('last_name', gridView, [
      {
        id: 1,
        order: 0,
        field_1: 'name',
        field_2: 'last_name',
        field_3: 'notes',
        field_4: false,
      },
    ])

    await UIHelpers.performSearch(tableComponent, 'last_name')

    await flushPromises()

    expect(
      tableComponent
        .findAll('.grid-view__column--matches-search')
        .filter((w) => w.html().includes('last_name')).length
    ).toBe(1)
  })

  test.skip('Editing a search highlighted cells value so it will no longer match warns', async () => {
    const { application, table, gridView } =
      await givenASingleSimpleTableInTheServer()

    const tableComponent = await testApp.mount(Table, {
      route: `/database/${application.id}/table/${table.id}/${gridView.id}?token=fake`,
    })

    await flushPromises()

    mockServer.resetMockEndpoints()
    mockServer.nextSearchForTermWillReturn('last_name', gridView, [
      {
        id: 1,
        order: 0,
        field_1: 'name',
        field_2: 'last_name',
        field_3: 'notes',
        field_4: false,
      },
    ])

    await UIHelpers.performSearch(tableComponent, 'last_name')

    const input = await UIHelpers.startEditForCellContaining(
      tableComponent,
      'last_name'
    )

    await input.setValue('Doesnt Match Search Term')
    await flushPromises()
    expect(
      tableComponent.html().includes('gridViewRow.rowNotMatchingSearch')
    ).toBe(true)

    await input.setValue('last_name')
    await flushPromises()

    expect(tableComponent.html()).not.toContain(
      'gridViewRow.rowNotMatchingSearch'
    )
  })

  test('Escape clears checked rows after the toolbar popup closes', async () => {
    const { tableComponent: table } = await givenAMountedTable()
    const row = table.get('.grid-view__left .grid-view__row')
    await row.trigger('mouseover')
    const checkbox = '.grid-view__row-checkbox input:checked'
    await row.get('.grid-view__row-checkbox input').setValue(true)
    expect(row.find(checkbox).exists()).toBe(true)

    const filter = table
      .getComponent({ name: 'ViewFilter' })
      .get('button.header__filter-link')
    filter.element.focus()
    await filter.trigger('click')
    await flushPromises()
    const popup = '.context.filters:not(.visibility-hidden)'
    expect(testApp.body.find(popup).exists()).toBe(true)
    await filter.trigger('keydown', { key: 'Escape' })
    expect(row.find(checkbox).exists()).toBe(true)
    await filter.trigger('click')
    expect(testApp.body.find(popup).exists()).toBe(false)
    expect(document.activeElement).toBe(filter.element)
    await filter.trigger('keydown', { key: 'Escape', repeat: true })
    expect(row.find(checkbox).exists()).toBe(true)
    await filter.trigger('keydown', { key: 'Escape' })
    expect(row.find(checkbox).exists()).toBe(false)
  })

  test('the view button yields to the editor without opening the view list on click', async () => {
    const { tableComponent: wrapper } = await givenAMountedTable()
    const button = 'button[data-highlight="views"]'
    expect(wrapper.get(button).attributes('type')).toBe('button')

    wrapper.getComponent({ name: 'ViewContext' }).vm.$emit('enable-rename')
    await flushPromises()
    const editor = wrapper.get(
      '[data-highlight="views"] [contenteditable="true"]'
    )
    expect(editor.element.closest('button')).toBeNull()
    expect(document.activeElement).toBe(editor.element)
    await editor.trigger('click')
    const views = wrapper.getComponent({ name: 'ViewsContext' })
    expect(views.vm.getRootContext().open).toBe(false)

    await editor.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(document.activeElement).toBe(wrapper.get(button).element)
    await wrapper.get(button).trigger('click')
    expect(views.vm.getRootContext().open).toBe(true)
  })

  test('removing the view while renaming leaves a working view selector', async () => {
    const { tableComponent: page } = await givenAMountedTable()
    const props = page.getComponent(TableComponent).props()
    page.unmount()
    const table = await testApp.mount(TableComponent, { props })
    table.getComponent({ name: 'ViewContext' }).vm.$emit('enable-rename')
    await flushPromises()
    expect(table.find('[contenteditable="true"]').exists()).toBe(true)

    await table.setProps({ view: undefined })
    expect(table.find('[contenteditable="true"]').exists()).toBe(false)
    await table.setProps({ view: props.view })
    expect(table.get('button[data-highlight="views"]').text()).toBe(
      props.view.name
    )
  })

  test('switching to local search reloads hidden rows once, then highlights locally', async () => {
    const { gridView, tableComponent } = await givenAMountedTable()
    const { resolveFirstCount, getRequestCount } =
      setupGridRefreshMocks(gridView)
    await flushPromises()
    const search = tableComponent.getComponent({ name: 'ViewSearch' })
    await search.get('button.header__filter-link').trigger('click')
    await flushPromises()
    const input = () => search.get('.header__search-form input')

    await search.get('.context__form .switch').trigger('click')
    await input().setValue('missing')
    await vi.waitFor(() => expect(getRequestCount()).toBe(1))
    resolveFirstCount()
    await vi.waitFor(() => expect(getRequestCount()).toBe(2))
    await flushPromises()

    await input().setValue('last_name')
    await vi.waitFor(() => {
      expect(
        tableComponent.get('.grid-view__column--matches-search').text()
      ).toContain('last_name')
    })
    expect(search.emitted('refresh')).toHaveLength(1)
  })

  test('Second refresh fires after first completes instead of being swallowed', async () => {
    const { gridView, tableComponent } = await givenAMountedTable()

    const { resolveFirstCount, getRequestCount } =
      setupGridRefreshMocks(gridView)

    const innerTable = tableComponent.findComponent({ name: 'Table' })

    const firstRefresh = innerTable.vm.refresh({})
    await new Promise((resolve) => setTimeout(resolve, 0))

    expect(getRequestCount()).toBe(1)

    const secondRefresh = innerTable.vm.refresh({})

    resolveFirstCount()
    await firstRefresh
    await secondRefresh
    await flushPromises()

    expect(getRequestCount()).toBeGreaterThan(2)
  })

  test('Three rapid refreshes: all run sequentially via queue', async () => {
    const { gridView, tableComponent } = await givenAMountedTable()

    const { resolveFirstCount, getRequestCount } =
      setupGridRefreshMocks(gridView)

    const innerTable = tableComponent.findComponent({ name: 'Table' })

    const callbackOrder = []
    const firstRefresh = innerTable.vm.refresh({
      callback: () => {
        callbackOrder.push('first')
      },
    })
    await new Promise((resolve) => setTimeout(resolve, 0))

    expect(getRequestCount()).toBe(1)

    innerTable.vm.refresh({
      callback: () => {
        callbackOrder.push('second')
      },
    })
    const thirdRefresh = innerTable.vm.refresh({
      callback: () => {
        callbackOrder.push('third')
      },
    })

    resolveFirstCount()
    await firstRefresh
    await thirdRefresh
    await flushPromises()

    // 5 not 6: first task's fetchRows is aborted (signal already cancelled
    // by onSuperseded when tasks 2/3 were added), so only fetchCount fires.
    expect(getRequestCount()).toBe(5)
    expect(callbackOrder).toEqual(['first', 'second', 'third'])
  })

  test('Refresh queue drains after concurrent refreshes complete', async () => {
    const { gridView, tableComponent } = await givenAMountedTable()

    const { resolveFirstCount } = setupGridRefreshMocks(gridView)

    const innerTable = tableComponent.findComponent({ name: 'Table' })

    const firstRefresh = innerTable.vm.refresh({})
    await new Promise((resolve) => setTimeout(resolve, 0))

    const secondRefresh = innerTable.vm.refresh({})

    resolveFirstCount()
    await firstRefresh
    await secondRefresh
    await flushPromises()

    expect(innerTable.vm.refreshQueue.queue.length).toBe(0)
    expect(innerTable.vm.refreshQueue.running).toBe(false)
  })

  test('Callback still runs when refresh is cancelled by abort', async () => {
    const { gridView, tableComponent } = await givenAMountedTable()

    setupGridRefreshMocks(gridView)

    const innerTable = tableComponent.findComponent({ name: 'Table' })
    const viewType = testApp._app.$registry.get('view', 'grid')
    const originalRefresh = viewType.refresh.bind(viewType)

    let callCount = 0
    vi.spyOn(viewType, 'refresh').mockImplementation((...args) => {
      callCount++
      if (callCount === 1) {
        throw new RefreshCancelledError()
      }
      return originalRefresh(...args)
    })

    const onSuccess = vi.fn()
    let callbackRan = false
    const refresh = innerTable.vm.refresh({
      onSuccess,
      callback: () => {
        callbackRan = true
      },
    })

    await refresh
    await flushPromises()

    expect(callbackRan).toBe(true)
    expect(onSuccess).not.toHaveBeenCalled()

    viewType.refresh.mockRestore()
  })

  test.each([
    ['field_created', (field) => ({ field, related_fields: [] })],
    ['field_restored', (field) => ({ field, related_fields: [] })],
  ])(
    'A %s realtime event adds the field on a table without views',
    async (eventName, eventData) => {
      const { table, tableComponent } = await givenAMountedTableWithoutViews()
      const field = {
        id: 99,
        table_id: table.id,
        name: 'New field',
        type: 'text',
        primary: false,
        read_only: false,
      }

      await realtimeHandlers()[eventName](
        { store: testApp.store, app: testApp._app },
        eventData(field)
      )
      await flushPromises()

      expect(testApp.store.getters['field/get'](field.id)).toBeDefined()
      expect(tableComponent.find('.loading-overlay').exists()).toBe(false)
    }
  )

  function realtimeHandlers() {
    const handlers = {}
    registerRealtimeEvents({
      registerEvent: (name, handler) => {
        handlers[name] = handler
      },
    })
    return handlers
  }

  async function givenAMountedTableWithoutViews() {
    mockServer.fakeSettings()
    mockServer.fakeAuthentication()
    const table = mockServer.createTable()
    mockServer.mock.onGet(`/database/field-rules/${table.id}/`).reply(200, [])
    const { application } = await mockServer.createAppAndWorkspace(table)
    mockServer.mock.onGet(`/database/views/table/${table.id}/`).reply(200, [])
    mockServer.createFields(application, table, [
      { name: 'Name', type: 'text', primary: true, read_only: false },
    ])
    const tableComponent = await testApp.mount(Table, {
      route: `/database/${application.id}/table/${table.id}?token=fake`,
    })
    return { table, tableComponent }
  }

  async function givenAMountedTable() {
    const { application, table, gridView } =
      await givenASingleSimpleTableInTheServer()
    const tableComponent = await testApp.mount(Table, {
      route: `/database/${application.id}/table/${table.id}/${gridView.id}?token=fake`,
    })
    return { application, table, gridView, tableComponent }
  }

  function setupGridRefreshMocks(gridView) {
    mockServer.resetMockEndpoints()
    let resolveFirstCount
    let gridRequestCount = 0
    const row = {
      id: 1,
      order: '1.00',
      field_1: 'name',
      field_2: 'last_name',
      field_3: 'notes',
      field_4: false,
    }
    mockServer.mock.onGet(`/database/views/grid/${gridView.id}/`).reply(() => {
      gridRequestCount++
      if (gridRequestCount === 1) {
        return new Promise((resolve) => {
          resolveFirstCount = () => resolve([200, { count: 1 }])
        })
      }
      return [200, { count: 1, results: [row] }]
    })
    mockServer.mock
      .onGet(`/database/views/grid/${gridView.id}/aggregations/`)
      .reply(200, {})
    return {
      resolveFirstCount: () => resolveFirstCount(),
      getRequestCount: () => gridRequestCount,
    }
  }

  async function givenASingleSimpleTableInTheServer() {
    mockServer.fakeSettings()
    mockServer.fakeAuthentication()

    const table = mockServer.createTable()
    mockServer.mock.onGet(`/database/field-rules/${table.id}/`).reply(200, [])

    const { application } = await mockServer.createAppAndWorkspace(table)
    const gridView = mockServer.createGridView(application, table, {})
    const fields = mockServer.createFields(application, table, [
      {
        name: 'Name',
        type: 'text',
        primary: true,
        read_only: false,
      },
      {
        name: 'Last name',
        type: 'text',
        read_only: false,
      },
      {
        name: 'Notes',
        type: 'long_text',
        read_only: false,
      },
      {
        name: 'Active',
        type: 'boolean',
        read_only: false,
      },
    ])

    mockServer.createGridRows(gridView, fields, [
      {
        id: 1,
        order: 0,
        field_1: 'name',
        field_2: 'last_name',
        field_3: 'notes',
        field_4: false,
      },
    ])
    return { application, table, gridView }
  }
})
