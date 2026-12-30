import { flushPromises, mount } from '@vue/test-utils'

import GridView from '@baserow/modules/database/components/view/grid/GridView'
import GridViewFieldDragging from '@baserow/modules/database/components/view/grid/GridViewFieldDragging'
import GridViewFreezeHandle from '@baserow/modules/database/components/view/grid/GridViewFreezeHandle'
import GridViewRowDragging from '@baserow/modules/database/components/view/grid/GridViewRowDragging'
import GridViewSection from '@baserow/modules/database/components/view/grid/GridViewSection'
import { GRID_VIEW_MULTI_SELECT_AREA } from '@baserow/modules/database/constants'
import { pathKey } from '@baserow/modules/database/utils/gridGroupByRender'
import { TestApp } from '@baserow/test/helpers/testApp'
import ButtonFloating from '@baserow/modules/core/components/ButtonFloating'
import RowCreateModal from '@baserow/modules/database/components/row/RowCreateModal'

describe('GridView component', () => {
  const fields = [
    { id: 1, name: 'Primary', primary: true },
    { id: 2, name: 'Hidden', primary: false },
    { id: 3, name: 'Visible', primary: false },
  ]
  const fieldOptions = {
    1: { order: 0, hidden: true },
    2: { order: 1, hidden: true },
    3: { order: 2, hidden: false },
  }

  test('leftFields includes the primary field when it is hidden', () => {
    const leftFields = GridView.computed.leftFields.call({
      fields,
      fieldOptions,
      frozenColumnCount: 2,
      hasFrozenColumns: true,
    })

    expect(leftFields.map((field) => field.id)).toEqual([1, 3])
  })

  test('rightVisibleFields includes the primary field when frozen columns are disabled', () => {
    const rightVisibleFields = GridView.computed.rightVisibleFields.call({
      rightFields: fields,
      fieldOptions,
    })

    expect(rightVisibleFields.map((field) => field.id)).toEqual([1, 3])
  })

  test('hiddenFields excludes the primary field when it is hidden', () => {
    const hiddenFields = GridView.computed.hiddenFields.call({
      rightFields: fields,
      fieldOptions,
    })

    expect(hiddenFields.map((field) => field.id)).toEqual([2])
  })

  test('freeze handle sortedFields includes the primary field when it is hidden', () => {
    const sortedFields = GridViewFreezeHandle.computed.sortedFields.call({
      fields,
      fieldOptions,
    })

    expect(sortedFields.map((field) => field.id)).toEqual([1, 3])
  })

  test('frozen columns fall back when group columns would crowd the viewport', () => {
    const context = {
      $refs: { gridView: { clientWidth: 800 } },
      fields: [{ id: 1, name: 'Primary', primary: true }],
      fieldOptions: { 1: { hidden: false, order: 0 } },
      frozenColumnCount: 1,
      gridViewRowDetailsWidth: 72,
      groupColumnsWidth: 0,
      getFieldWidth: () => 200,
      canFitFrozenColumns: true,
    }

    GridView.methods.checkCanFitFrozenColumns.call(context)
    expect(context.canFitFrozenColumns).toBe(true)

    context.groupColumnsWidth = 400
    GridView.methods.checkCanFitFrozenColumns.call(context)
    expect(context.canFitFrozenColumns).toBe(false)
  })

  test.each([
    [1024, 130.4],
    // The default 240px application sidebar leaves a 784px grid at a 1024px
    // browser viewport.
    [784, 82.4],
  ])(
    'five group columns leave a usable data pane at a %ipx grid width',
    (gridViewWidth, expectedGroupWidth) => {
      const groupBys = Array.from({ length: 5 }, (_, index) => ({
        id: index,
        width: 200,
      }))
      const groupByWidths = GridView.computed.groupByWidths.call({
        isColumnLayout: true,
        activeGroupBys: groupBys,
        gridViewWidth,
        gridViewRowDetailsWidth: 72,
      })
      const groupColumnsWidth = GridView.computed.groupColumnsWidth.call({
        groupByWidths,
      })
      const leftWidth = GridView.computed.leftWidth.call({
        leftFieldsWidth: 0,
        gridViewRowDetailsWidth: 72,
        groupColumnsWidth,
      })

      expect(groupByWidths).toEqual(Array(5).fill(expectedGroupWidth))
      expect(gridViewWidth - leftWidth).toBeCloseTo(300)
      expect(groupBys.map(({ width }) => width)).toEqual(Array(5).fill(200))
    }
  )

  test('effective group width changes recalculate grid geometry', () => {
    const fieldsUpdated = vi.fn()
    const nextTick = vi.fn((callback) => callback())
    const context = { fieldsUpdated, $nextTick: nextTick }

    GridView.watch.groupColumnsWidth.call(context, 240, 200)

    expect(nextTick).toHaveBeenCalledOnce()
    expect(fieldsUpdated).toHaveBeenCalledOnce()

    GridView.watch.groupColumnsWidth.call(context, 240, 240)
    expect(nextTick).toHaveBeenCalledOnce()
    expect(fieldsUpdated).toHaveBeenCalledOnce()

    expect(
      GridView.computed.groupColumnsWidth.call({ groupByWidths: [] })
    ).toBe(0)
  })

  test.each([
    [[82.4, 82.4], [200, 200], true],
    [[200, 200], [200, 200], false],
    [[78, 200], [40, 200], false],
  ])(
    'group width resize handles responsive state for rendered widths %j',
    (renderedGroupByWidths, configuredWidths, expected) => {
      expect(
        GridViewSection.computed.groupByWidthsAreResponsivelyFitted.call({
          activeGroupBys: configuredWidths.map((width) => ({ width })),
          renderedGroupByWidths,
          groupColumnsWidth: renderedGroupByWidths.reduce(
            (total, width) => total + width,
            0
          ),
          GRID_VIEW_MIN_FIELD_WIDTH: 78,
        })
      ).toBe(expected)
    }
  )

  test('row dragging starts after group columns only in column layout', async () => {
    const testApp = new TestApp()
    try {
      const mockServer = testApp.mockServer
      const store = testApp.store
      const table = mockServer.createTable()
      const { application } = await mockServer.createAppAndWorkspace(table)
      const groupBys = [
        {
          id: 10,
          field: 2,
          order: 'ASC',
          type: 'default',
          width: 200,
          _: { loading: false },
        },
      ]
      const view = mockServer.createGridView(application, table, { groupBys })
      view.group_by_layout = 'column'
      mockServer.createFields(application, table, [
        {
          id: 1,
          name: 'Name',
          order: 0,
          type: 'text',
          primary: true,
          text_default: '',
        },
        {
          id: 2,
          name: 'Team',
          order: 1,
          type: 'text',
          primary: false,
          text_default: '',
        },
      ])
      await store.dispatch('field/fetchAll', { table })
      const mountedFields = store.getters['field/getAll']
      const primary = store.getters['field/getPrimary']
      mockServer.createGridRows(view, mountedFields, [])
      await store.dispatch('page/view/grid/fetchInitial', {
        gridId: view.id,
        fields: mountedFields,
        primary,
      })
      await store.dispatch('page/view/grid/updateActiveGroupBys', groupBys)
      await store.dispatch('page/view/grid/setGroupByLayout', 'column')

      const wrapper = await testApp.mount(GridView, {
        props: {
          fields: mountedFields,
          view,
          table,
          database: application,
          readOnly: false,
          storePrefix: 'page/',
          row: null,
        },
      })

      expect(wrapper.findComponent(GridViewRowDragging).props('offset')).toBe(
        200
      )
      await wrapper.setProps({ view: { ...view, group_by_layout: 'section' } })
      expect(wrapper.findComponent(GridViewRowDragging).props('offset')).toBe(0)
    } finally {
      await testApp.afterEach()
    }
  })

  describe('drag listeners', () => {
    const fields = [
      { id: 1, name: 'A' },
      { id: 2, name: 'B' },
      { id: 3, name: 'C' },
    ]
    const rows = [{ id: 1 }, { id: 2 }, { id: 3 }]
    const press = (y = 0) => ({
      type: 'mousedown',
      button: 0,
      preventDefault() {},
      clientX: 0,
      clientY: y,
    })
    const move = (x, y, buttons = 1) =>
      window.dispatchEvent(
        new MouseEvent('mousemove', { clientX: x, clientY: y, buttons })
      )
    const release = (button = 0) =>
      window.dispatchEvent(new MouseEvent('mouseup', { button }))
    const pressPage = (button) =>
      window.dispatchEvent(new MouseEvent('mousedown', { button }))
    const pressHandle = (start) => {
      document.body.addEventListener('mousedown', start, { once: true })
      document.body.dispatchEvent(
        new MouseEvent('mousedown', { bubbles: true })
      )
    }

    const mountDragging = (Component, props) => {
      const dispatch = vi.fn().mockResolvedValue()
      const getters = {
        'view/grid/getAllFieldOptions': {},
        'view/grid/getActiveGroupBys': [],
        'view/grid/getRowHeight': 33,
        'view/grid/getBufferStartIndex': 0,
        'view/grid/getCount': rows.length,
        'view/grid/getAllRows': rows,
        'view/grid/getGroupByLayout': 'section',
        'view/grid/getGroupBySectionRowsMap': {},
      }
      const wrapper = mount(Component, {
        props: { view: { id: 1 }, readOnly: false, storePrefix: '', ...props },
        global: { mocks: { $store: { dispatch, getters } } },
      })
      const calls = (action) =>
        dispatch.mock.calls.filter(([type]) => type === `view/grid/${action}`)
      return { wrapper, calls }
    }

    // 300px wide viewport over 600px of 200px wide columns.
    const mountFieldDragging = () =>
      mountDragging(GridViewFieldDragging, {
        fields,
        getScrollElement: () => ({
          getBoundingClientRect: () => ({ left: 0 }),
        }),
        getScrollableElement: () => ({
          scrollLeft: 0,
          clientWidth: 300,
          scrollWidth: 600,
        }),
      })

    const mountRowDragging = () =>
      mountDragging(GridViewRowDragging, {
        table: { id: 1 },
        allVisibleFields: fields,
        allFieldsInTable: fields,
        getScrollElement: () => ({
          scrollTop: 0,
          getBoundingClientRect: () => ({ top: 0, bottom: 330 }),
        }),
      })

    afterEach(() => {
      vi.useRealTimers()
    })

    test('a column drag started twice moves once and ends on a lost release', async () => {
      const { wrapper, calls } = mountFieldDragging()
      const dragging = wrapper.vm

      // Drop column A onto the right half of column B.
      dragging.start(fields[0], press())
      pressHandle((event) => dragging.start(fields[0], event))
      move(350, 0)
      release()
      await flushPromises()
      expect(calls('updateSingleFieldOptionOrder')).toHaveLength(1)

      dragging.start(fields[0], press())
      move(350, 0)
      move(350, 0, 0)
      release()
      await flushPromises()
      expect(calls('updateSingleFieldOptionOrder')).toHaveLength(1)

      dragging.start(fields[0], press())
      move(350, 0)
      pressPage(0)
      release()
      await flushPromises()
      expect(calls('updateSingleFieldOptionOrder')).toHaveLength(1)

      dragging.start(fields[0], press())
      move(350, 0)
      pressPage(1)
      release(1)
      dragging.start(fields[1], { ...press(), button: 1 })
      await flushPromises()
      expect(calls('updateSingleFieldOptionOrder')).toHaveLength(1)
      release()
      await flushPromises()
      expect(calls('updateSingleFieldOptionOrder')).toHaveLength(2)
      wrapper.unmount()
    })

    test('a column deleted or hidden while it is dragged is not reordered', async () => {
      const { wrapper, calls } = mountFieldDragging()

      wrapper.vm.start(fields[0], press())
      move(350, 0)
      await wrapper.setProps({ fields: fields.slice(1) })
      release()
      await flushPromises()

      expect(calls('updateSingleFieldOptionOrder')).toHaveLength(0)
      wrapper.unmount()
    })

    test('a column drag auto-scrolls again after one ended while auto-scrolling', () => {
      vi.useFakeTimers()
      const { wrapper } = mountFieldDragging()

      // Past the right edge of the viewport, so the grid auto-scrolls.
      wrapper.vm.start(fields[0], press())
      move(250, 0)
      release()
      wrapper.vm.start(fields[0], press())
      move(250, 0)

      expect(wrapper.emitted('scroll')).toHaveLength(2)
      wrapper.unmount()
    })

    test('a row drag started twice moves once and ends on a lost release', async () => {
      const { wrapper, calls } = mountRowDragging()
      const dragging = wrapper.vm

      // Drop row 1 below the last row, away from the auto-scroll edges.
      dragging.start(rows[0], press())
      pressHandle((event) => dragging.start(rows[0], event))
      move(0, 150)
      release()
      await flushPromises()
      expect(calls('moveRow')).toHaveLength(1)

      dragging.start(rows[0], press())
      move(0, 150)
      move(0, 150, 0)
      release()
      await flushPromises()
      expect(calls('moveRow')).toHaveLength(1)

      dragging.start(rows[0], press())
      move(0, 150)
      pressPage(0)
      release()
      await flushPromises()
      expect(calls('moveRow')).toHaveLength(1)

      dragging.start(rows[0], press())
      move(0, 150)
      pressPage(2)
      release(2)
      dragging.start(rows[1], { ...press(), button: 2 })
      await flushPromises()
      expect(calls('moveRow')).toHaveLength(1)
      release()
      await flushPromises()
      expect(calls('moveRow')[1][1].row).toEqual(rows[0])
      wrapper.unmount()
    })
  })

  // The post-drag click of a multi-select lands on the rows container; that must not
  // cancel the selection. Regression for group-by, whose rows use their own containers.
  const runCancel = (targetClass) => {
    const dispatch = vi.fn()
    const gridViewEl = document.createElement('div')
    const target = document.createElement('div')
    target.className = targetClass
    gridViewEl.appendChild(target)
    GridView.methods.cancelMultiSelectIfActive.call(
      {
        storePrefix: '',
        $refs: { gridView: gridViewEl },
        $store: {
          getters: {
            'view/grid/getSelectionType': GRID_VIEW_MULTI_SELECT_AREA,
            'view/grid/isMultiSelectActive': true,
          },
          dispatch,
        },
      },
      { shiftKey: false, target }
    )
    return dispatch
  }

  test.each([
    'grid-view__rows',
    'grid-view__row',
    'grid-view__group-by-rows',
    'grid-view__group-by-rows-row',
  ])(
    'cancelMultiSelectIfActive keeps the selection for a click on %s',
    (cls) => {
      expect(runCancel(cls)).not.toHaveBeenCalled()
    }
  )

  test('cancelMultiSelectIfActive cancels a click outside the rows', () => {
    expect(runCancel('some-toolbar-element')).toHaveBeenCalledWith(
      'view/grid/clearAndDisableMultiSelect'
    )
  })

  const navFields = [{ id: 1 }, { id: 2 }, { id: 3 }]
  const runSelectNext = ({ field, direction }) => {
    const dispatch = vi.fn()
    GridView.methods.selectNextCell.call(
      {
        storePrefix: '',
        allVisibleFields: navFields,
        fields: navFields,
        $store: { getters: {}, dispatch },
        scrollToGroupByRowIfNeeded: vi.fn(),
        _emitPresenceCellFocus: vi.fn(),
      },
      { row: { id: 10 }, field, direction }
    )
    return dispatch
  }

  test.each([
    ['next', navFields[2]],
    ['previous', navFields[0]],
  ])(
    'selectNextCell keeps the cell selected at the %s boundary',
    (direction, field) => {
      // Regression: arrow/Tab at the first/last field must not unselect the cell.
      expect(runSelectNext({ field, direction })).not.toHaveBeenCalled()
    }
  )

  test('selectNextCell moves to the next field within bounds', () => {
    expect(
      runSelectNext({ field: navFields[0], direction: 'next' })
    ).toHaveBeenCalledWith('view/grid/setSelectedCell', {
      rowId: 10,
      fieldId: 2,
      fields: navFields,
    })
  })

  const groupFields = [
    { id: 1, name: 'Name', type: 'text', primary: true },
    { id: 2, name: 'Team', type: 'text' },
  ]
  const createGroupedAddRowAfterContext = (rows) => {
    const addRow = vi.fn()
    return {
      addRow,
      context: {
        storePrefix: '',
        fields: groupFields,
        activeGroupBys: [{ field: 2 }],
        viewHasGroupBys: true,
        $registry: {
          get: () => ({
            getGroupValueFromRowValue: (_field, value) => value,
          }),
        },
        $store: {
          getters: {
            'view/grid/getAllRows': rows,
          },
        },
        addRow,
        getGroupByFields: GridView.methods.getGroupByFields,
        getGroupPathForRow: GridView.methods.getGroupPathForRow,
        rowsBelongToSameGroup: GridView.methods.rowsBelongToSameGroup,
      },
    }
  }

  test('addRowAfter inserts before the next row when it is in the same group', () => {
    const selectedRow = { id: 1, field_2: 'A' }
    const nextRow = { id: 2, field_2: 'A' }
    const { addRow, context } = createGroupedAddRowAfterContext([
      selectedRow,
      nextRow,
    ])

    GridView.methods.addRowAfter.call(context, selectedRow)

    expect(addRow).toHaveBeenCalledWith(
      { groupPath: { field_2: 'A' }, before: nextRow },
      {}
    )
  })

  test('addRowAfter appends to the selected group before a different group', () => {
    const selectedRow = { id: 1, field_2: 'A' }
    const nextRow = { id: 2, field_2: 'B' }
    const { addRow, context } = createGroupedAddRowAfterContext([
      selectedRow,
      nextRow,
    ])

    GridView.methods.addRowAfter.call(context, selectedRow)

    expect(addRow).toHaveBeenCalledWith(
      { groupPath: { field_2: 'A' }, before: null },
      {}
    )
  })

  describe('grouped row dragging', () => {
    const groupField = { id: 2, type: 'text' }
    const groupPath = { field_2: 'A' }
    const sectionKey = pathKey(groupPath, [groupField])
    const row = { id: 20 }
    const context = {
      sourceRowLocation: { sectionKey, position: 1 },
      row,
    }

    test.each([1, 2])(
      'treats insertion position %s beside the source row as a no-op',
      (position) => {
        expect(
          GridViewRowDragging.methods.isGroupedTargetNoop.call(context, {
            sectionKey,
            position,
          })
        ).toBe(true)
      }
    )

    test('keeps a cross-group insertion available', () => {
      expect(
        GridViewRowDragging.methods.isGroupedTargetNoop.call(context, {
          sectionKey: pathKey({ field_2: 'B' }, [groupField]),
          position: 1,
        })
      ).toBe(false)
    })

    test('does not dispatch a move when the pointer has no valid target', async () => {
      const dispatch = vi.fn()
      const dragContext = {
        targetAvailable: false,
        cancel: vi.fn(),
        $store: { dispatch },
      }

      await GridViewRowDragging.methods.up.call(dragContext, {
        button: 0,
        preventDefault: vi.fn(),
      })

      expect(dragContext.cancel).toHaveBeenCalledOnce()
      expect(dispatch).not.toHaveBeenCalled()
    })

    test('dispatches an explicit cross-group insertion target', async () => {
      const dispatch = vi.fn().mockResolvedValue()
      const before = { id: 30 }
      const targetPath = { field_2: 'B' }
      const targetDisplay = { field_2: { id: 2, value: 'B' } }
      const dragContext = {
        targetAvailable: true,
        isGroupByMode: true,
        cancel: vi.fn(),
        getScrollElement: () => ({ scrollTop: 40 }),
        $store: { dispatch },
        storePrefix: '',
        table: { id: 1 },
        view: { id: 2 },
        allFieldsInTable: [groupField],
        row,
        targetRow: before,
        sourceGroupPath: groupPath,
        groupTarget: { path: targetPath, display: targetDisplay },
      }

      await GridViewRowDragging.methods.up.call(dragContext, {
        button: 0,
        preventDefault: vi.fn(),
      })

      expect(dispatch).toHaveBeenCalledWith('view/grid/moveRow', {
        table: dragContext.table,
        grid: dragContext.view,
        fields: dragContext.allFieldsInTable,
        getScrollTop: expect.any(Function),
        row,
        before,
        sourceGroupPath: groupPath,
        targetGroupPath: targetPath,
        targetGroupDisplay: targetDisplay,
      })
    })
  })

  describe('presence focus after the row edit modal closes', () => {
    const makeContext = ({ cellSelected }) => ({
      presenceFocus: {
        reemitLastFocus: vi.fn(),
        clearFocus: vi.fn(),
      },
      selectedCellComponents: cellSelected ? [{}] : [],
      $emit: vi.fn(),
      _restorePresenceFocusAfterRowModal:
        GridView.methods._restorePresenceFocusAfterRowModal,
    })

    test('rowEditModalHidden re-emits the cell focus when a cell is still selected', () => {
      const ctx = makeContext({ cellSelected: true })

      GridView.methods.rowEditModalHidden.call(ctx, { row: undefined })

      expect(ctx.presenceFocus.reemitLastFocus).toHaveBeenCalledOnce()
      expect(ctx.presenceFocus.clearFocus).not.toHaveBeenCalled()
    })

    test('rowEditModalHidden clears the transmitted focus when no cell is selected', () => {
      const ctx = makeContext({ cellSelected: false })

      GridView.methods.rowEditModalHidden.call(ctx, { row: undefined })

      expect(ctx.presenceFocus.clearFocus).toHaveBeenCalledOnce()
      expect(ctx.presenceFocus.reemitLastFocus).not.toHaveBeenCalled()
    })

    test('route-driven close clears the grid focus when no cell is selected', () => {
      const ctx = makeContext({ cellSelected: false })
      ctx.$refs = {
        rowEditModal: { clearPresenceFocus: vi.fn(), hide: vi.fn() },
        left: { $refs: { body: { scrollTop: 0 } } },
      }
      ctx.$store = { dispatch: vi.fn() }
      ctx.storePrefix = ''
      ctx.view = {}
      ctx.fields = []

      GridView.watch.row.handler.call(ctx, null, { id: 1 })

      expect(ctx.$refs.rowEditModal.clearPresenceFocus).toHaveBeenCalledOnce()
      expect(ctx.presenceFocus.clearFocus).toHaveBeenCalledOnce()
      expect(ctx.presenceFocus.reemitLastFocus).not.toHaveBeenCalled()
      expect(ctx.$refs.rowEditModal.hide).toHaveBeenCalledWith(false)
    })

    test('route-driven close re-emits the cell focus when a cell is selected', () => {
      const ctx = makeContext({ cellSelected: true })
      ctx.$refs = {
        rowEditModal: { clearPresenceFocus: vi.fn(), hide: vi.fn() },
        left: { $refs: { body: { scrollTop: 0 } } },
      }
      ctx.$store = { dispatch: vi.fn() }
      ctx.storePrefix = ''
      ctx.view = {}
      ctx.fields = []

      GridView.watch.row.handler.call(ctx, null, { id: 1 })

      expect(ctx.presenceFocus.reemitLastFocus).toHaveBeenCalledOnce()
      expect(ctx.presenceFocus.clearFocus).not.toHaveBeenCalled()
    })
  })

  describe('floating add row button', () => {
    let testApp = null

    beforeEach(() => {
      testApp = new TestApp()
    })

    afterEach(async () => {
      await testApp.afterEach()
    })

    const mountGrid = async ({
      readOnly = false,
      tableOverrides = {},
    } = {}) => {
      const { mockServer, store } = testApp
      const table = { ...mockServer.createTable(), ...tableOverrides }
      const { application } = await mockServer.createAppAndWorkspace(table)
      const view = mockServer.createGridView(application, table, {})
      mockServer.createFields(application, table, [
        {
          id: 1,
          name: 'Name',
          order: 0,
          type: 'text',
          primary: true,
          text_default: '',
        },
      ])
      await store.dispatch('field/fetchAll', { table })
      const fields = store.getters['field/getAll']
      const primary = store.getters['field/getPrimary']
      mockServer.createGridRows(view, fields, [])
      await store.dispatch('page/view/grid/fetchInitial', {
        gridId: view.id,
        fields,
        primary,
      })
      const wrapper = await testApp.mount(GridView, {
        props: {
          fields,
          view,
          table,
          database: application,
          readOnly,
          storePrefix: 'page/',
        },
      })
      return { wrapper, table, view, store, mockServer }
    }

    test('opens the row create modal', async () => {
      const { wrapper } = await mountGrid()

      await wrapper.findComponent(ButtonFloating).trigger('click')

      const modal = wrapper
        .findComponent(RowCreateModal)
        .findComponent({ name: 'Modal' })
      expect(modal.vm.open).toBe(true)
    })

    test.each([
      ['read-only', { readOnly: true }],
      [
        'one-way data sync',
        {
          tableOverrides: {
            data_sync: { two_way_sync: false, synced_properties: [] },
          },
        },
      ],
    ])('is hidden for a %s grid', async (_, options) => {
      const { wrapper } = await mountGrid(options)

      expect(wrapper.findComponent(ButtonFloating).exists()).toBe(false)
      expect(wrapper.findComponent(RowCreateModal).exists()).toBe(false)
    })

    test('creates the row with the view id and reports success to the modal', async () => {
      const { wrapper, table, view, store, mockServer } = await mountGrid()
      mockServer.mock
        .onPost(`/database/rows/table/${table.id}/batch/`)
        .reply(200, {
          items: [{ id: 1, order: '1.00000000000000000000', field_1: 'Alice' }],
        })
      const callback = vi.fn()

      wrapper
        .findComponent(RowCreateModal)
        .vm.$emit('created', { row: { field_1: 'Alice' }, callback })
      await flushPromises()

      expect(callback).toHaveBeenCalledWith()
      expect(mockServer.mock.history.post[0].params).toEqual({
        view: view.id,
        include_metadata: true,
      })
      expect(
        store.getters['page/view/grid/getAllRows'].map((row) => row.id)
      ).toEqual([1])
    })

    test('passes the backend error to the modal', async () => {
      const { wrapper, table, mockServer } = await mountGrid()
      mockServer.mock
        .onPost(`/database/rows/table/${table.id}/batch/`)
        .reply(500)
      const callback = vi.fn()

      wrapper
        .findComponent(RowCreateModal)
        .vm.$emit('created', { row: { field_1: 'Alice' }, callback })
      await flushPromises()

      expect(callback).toHaveBeenCalledOnce()
      expect(callback.mock.calls[0][0]).toBeTruthy()
    })

    test('keeps both halves in line when the browser scrolls one body to show a focused control', async () => {
      const { wrapper } = await mountGrid()
      const bodies = ['.grid-view__left', '.grid-view__right'].map((section) =>
        wrapper.get(`${section} .grid-view__body`)
      )
      bodies.forEach(({ element }) => {
        let top = 0
        Object.defineProperty(element, 'scrollTop', {
          configurable: true,
          get: () => top,
          set: (value) => {
            top = value
          },
        })
      })

      bodies[0].element.scrollTop = 500
      await bodies[0].trigger('scroll')

      expect(bodies[1].element.scrollTop).toBe(500)

      bodies[1].element.scrollTop = 120
      await bodies[1].trigger('scroll')

      expect(bodies[0].element.scrollTop).toBe(120)
    })
  })
})
