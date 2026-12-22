import {
  HEADER_HEIGHT,
  ROW_HEIGHT,
  ADD_ROW_HEIGHT,
  GROUP_GAP,
  GROUP_BY_LAYOUT_SECTION,
  GROUP_BY_LAYOUT_COLUMN,
  buildLayout,
  pathKey,
  pathFromKey,
  renderViewport,
  resolveGroupByRowMoveTarget,
  visibleGroupDepthPageInViewport,
  visibleGroupPagesInViewport,
  visibleSectionsInViewport,
} from '@baserow/modules/database/utils/gridGroupByRender'

const textField = (id) => ({ id, name: `field ${id}`, type: 'text' })

const buildSectionRows = (entries, fields) => {
  const map = new Map()
  for (const { path, rows } of entries) {
    const bucket = new Map()
    rows.forEach((row, position) => bucket.set(position, row))
    map.set(pathKey(path, fields), bucket)
  }
  return map
}

describe('gridGroupByRender', () => {
  test('pathKey is stable and depth-aware', () => {
    expect(
      pathKey({ field_2: 'B', field_1: 'A' }, [textField(1), textField(2)])
    ).toBe(
      pathKey({ field_1: 'A', field_2: 'B' }, [textField(1), textField(2)])
    )
    expect(pathKey({ field_1: 'A' }, [textField(1)])).not.toBe(
      pathKey({ field_1: 'A', field_2: 'B' }, [textField(1), textField(2)])
    )
    expect(pathKey({ field_1: 'A' }, [textField(1)])).not.toBe(
      pathKey({ field_2: 'A' }, [textField(2)])
    )
  })

  test('pathKey treats m2m id arrays as a set (order-insensitive)', () => {
    const fields = [{ id: 2, type: 'multiple_collaborators' }]
    expect(pathKey({ field_2: [8, 6, 7] }, fields)).toBe(
      pathKey({ field_2: [6, 7, 8] }, fields)
    )
    // Different sets still produce different keys.
    expect(pathKey({ field_2: [6, 7] }, fields)).not.toBe(
      pathKey({ field_2: [6, 8] }, fields)
    )
  })

  // An optimistically-emptied group keeps its node (for reconciliation) at row_count 0,
  // but its banner must not be rendered. Covers each group-value shape.
  describe.each([
    { name: 'collaborator', empty: [100], full: [200] },
    { name: 'link row', empty: [100], full: [200] },
    { name: 'multiple select', empty: [100], full: [200] },
    { name: 'single select', empty: 100, full: 200 },
  ])('hides emptied $name groups', ({ empty, full }) => {
    const fields = [{ id: 2, type: 'group' }]
    const visibleHeaderKeys = (layout) =>
      layout.items
        .filter((item) => item.type === 'header')
        .map((item) => pathKey(item.path, fields))

    test('tree layout', () => {
      const layout = buildLayout({
        nodes: [
          { path: { field_2: empty }, depth: 0, row_count: 0 },
          { path: { field_2: full }, depth: 0, row_count: 2 },
        ],
        collapse: { mode: 'expand', paths: [] },
        fields,
      })
      expect(visibleHeaderKeys(layout)).toEqual([
        pathKey({ field_2: full }, fields),
      ])
    })

    test('paged layout', () => {
      const layout = buildLayout({
        pages: {
          '': {
            parentPath: {},
            totalSiblingCount: 2,
            nodes: {
              0: {
                path: { field_2: empty },
                depth: 0,
                row_count: 0,
                sibling_index: 0,
                row_offset: 0,
              },
              1: {
                path: { field_2: full },
                depth: 0,
                row_count: 2,
                sibling_index: 1,
                row_offset: 0,
              },
            },
          },
        },
        collapse: { mode: 'expand', paths: [] },
        fields,
      })
      expect(visibleHeaderKeys(layout)).toEqual([
        pathKey({ field_2: full }, fields),
      ])
      // The remaining group becomes the first visible one, so no leading gap.
      const header = layout.items.find((item) => item.type === 'header')
      expect(header.y).toBe(0)
    })
  })

  test('buildLayout emits headers, leaf row sections, and add-row trailers', () => {
    const fields = [textField(1), textField(2)]
    const layout = buildLayout({
      nodes: [
        { path: { field_1: 'A' }, depth: 0, row_count: 3 },
        { path: { field_1: 'A', field_2: 'X' }, depth: 1, row_count: 2 },
        { path: { field_1: 'A', field_2: 'Y' }, depth: 1, row_count: 1 },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })

    expect(layout.items.map((item) => item.type)).toEqual([
      'header',
      'header',
      'rowSection',
      'addRow',
      'header',
      'rowSection',
      'addRow',
    ])
    expect(layout.totalRowCount).toBe(3)
    expect(layout.items.filter((item) => item.type === 'rowSection')).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ rowCount: 2, firstGlobalRowOffset: 0 }),
        expect.objectContaining({ rowCount: 1, firstGlobalRowOffset: 2 }),
      ])
    )
  })

  describe('resolveGroupByRowMoveTarget', () => {
    const fields = [textField(1)]
    const pathA = { field_1: 'A' }
    const pathB = { field_1: 'B' }
    const displayB = { field_1: { id: 2, value: 'B' } }
    const rowA1 = { id: 1 }
    const rowA2 = { id: 2 }
    const rowB1 = { id: 3 }
    const layout = buildLayout({
      nodes: [
        { path: pathA, depth: 0, row_count: 2 },
        { path: pathB, display: displayB, depth: 0, row_count: 1 },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })
    const sectionRows = buildSectionRows(
      [
        { path: pathA, rows: [rowA1, rowA2] },
        { path: pathB, rows: [rowB1] },
      ],
      fields
    )
    const sectionA = layout.items.find(
      (item) => item.type === 'rowSection' && item.path.field_1 === 'A'
    )
    const sectionB = layout.items.find(
      (item) => item.type === 'rowSection' && item.path.field_1 === 'B'
    )
    const addRowB = layout.items.find(
      (item) => item.type === 'addRow' && item.path.field_1 === 'B'
    )

    test('resolves visible row boundaries and the explicit end-of-group slot', () => {
      expect(
        resolveGroupByRowMoveTarget({
          layout,
          sectionRows,
          contentY: sectionA.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toMatchObject({
        before: rowA1,
        path: pathA,
        position: 0,
        y: sectionA.y,
      })

      expect(
        resolveGroupByRowMoveTarget({
          layout,
          sectionRows,
          contentY: addRowB.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toMatchObject({
        before: null,
        path: pathB,
        display: displayB,
        position: 1,
        y: addRowB.y,
      })
    })

    test('allows a same-group target but rejects cross-group targets when constrained', () => {
      expect(
        resolveGroupByRowMoveTarget({
          layout,
          sectionRows,
          contentY: sectionA.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: false,
        })
      ).not.toBeNull()
      expect(
        resolveGroupByRowMoveTarget({
          layout,
          sectionRows,
          contentY: sectionB.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: false,
        })
      ).toBeNull()
    })

    test('rejects headers, collapsed groups, and unloaded row slots', () => {
      const headerA = layout.items.find(
        (item) => item.type === 'header' && item.path.field_1 === 'A'
      )
      expect(
        resolveGroupByRowMoveTarget({
          layout,
          sectionRows,
          contentY: headerA.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toBeNull()

      const collapsedLayout = buildLayout({
        nodes: [{ path: pathB, depth: 0, row_count: 1 }],
        collapse: { mode: 'expand', paths: [pathB] },
        fields,
      })
      expect(
        resolveGroupByRowMoveTarget({
          layout: collapsedLayout,
          sectionRows,
          contentY: 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toBeNull()

      const sparseRows = new Map([[pathKey(pathB, fields), new Map()]])
      expect(
        resolveGroupByRowMoveTarget({
          layout,
          sectionRows: sparseRows,
          contentY: sectionB.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toBeNull()

      const sparseRowsBeforeLoadedRow = new Map([
        [pathKey(pathA, fields), new Map([[1, rowA2]])],
      ])
      expect(
        resolveGroupByRowMoveTarget({
          layout,
          sectionRows: sparseRowsBeforeLoadedRow,
          // The nearest boundary is before loaded row A2, but the pointer itself
          // is still over the unloaded A1 placeholder and must remain invalid.
          contentY: sectionA.y + ROW_HEIGHT * 0.75,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toBeNull()
    })

    test('resolves the same targets in a paged layout', () => {
      const pagedLayout = buildLayout({
        pages: {
          '': {
            parentPath: {},
            totalSiblingCount: 2,
            nodes: {
              0: {
                path: pathA,
                depth: 0,
                row_count: 2,
                sibling_index: 0,
                row_offset: 0,
              },
              1: {
                path: pathB,
                display: displayB,
                depth: 0,
                row_count: 1,
                sibling_index: 1,
                row_offset: 0,
              },
            },
          },
        },
        collapse: { mode: 'expand', paths: [] },
        fields,
      })
      const pagedSectionA = pagedLayout.items.find(
        (item) => item.type === 'rowSection' && item.path.field_1 === 'A'
      )
      const pagedAddRowB = pagedLayout.items.find(
        (item) => item.type === 'addRow' && item.path.field_1 === 'B'
      )

      expect(
        resolveGroupByRowMoveTarget({
          layout: pagedLayout,
          sectionRows,
          contentY: pagedSectionA.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toMatchObject({
        before: rowA1,
        path: pathA,
        position: 0,
        y: pagedSectionA.y,
      })

      expect(
        resolveGroupByRowMoveTarget({
          layout: pagedLayout,
          sectionRows,
          contentY: pagedAddRowB.y + 1,
          fields,
          sourcePath: pathA,
          allowCrossGroup: true,
        })
      ).toMatchObject({
        before: null,
        path: pathB,
        display: displayB,
        position: 1,
        y: pagedAddRowB.y,
      })
    })
  })

  test('an empty loaded paged layout keeps a top-level add-row line', () => {
    const fields = [textField(1)]

    const layout = buildLayout({
      pages: {
        '': { parentPath: {}, totalSiblingCount: 0, nodes: {} },
      },
      collapse: { mode: 'expand', paths: [] },
      fields,
    })
    expect(layout.items).toEqual([
      { type: 'addRow', depth: 0, path: {}, y: 0, height: ADD_ROW_HEIGHT },
    ])
    expect(layout.totalHeight).toBe(ADD_ROW_HEIGHT)
    expect(layout.totalRowCount).toBe(0)

    // A tree without a loaded root page renders nothing, so the add-row line
    // doesn't flash while the first request is in flight.
    const unloaded = buildLayout({
      pages: {},
      collapse: { mode: 'expand', paths: [] },
      fields,
    })
    expect(unloaded.items).toEqual([])
  })

  test('add-row trailers keep the small height when the view row height is larger', () => {
    const fields = [textField(1)]
    const rowHeight = 99

    const treeLayout = buildLayout({
      nodes: [{ path: { field_1: 'A' }, depth: 0, row_count: 2 }],
      collapse: { mode: 'expand', paths: [] },
      fields,
      rowHeight,
    })
    const [, treeSection, treeAddRow] = treeLayout.items
    expect(treeSection.height).toBe(2 * rowHeight)
    expect(treeAddRow.height).toBe(ADD_ROW_HEIGHT)
    expect(treeAddRow.y).toBe(HEADER_HEIGHT + 2 * rowHeight)
    expect(treeLayout.totalHeight).toBe(
      HEADER_HEIGHT + 2 * rowHeight + ADD_ROW_HEIGHT
    )

    const pagedLayout = buildLayout({
      pages: {
        '': {
          parentPath: {},
          totalSiblingCount: 1,
          nodes: {
            0: {
              path: { field_1: 'A' },
              depth: 0,
              row_count: 2,
              sibling_index: 0,
              row_offset: 0,
            },
          },
        },
      },
      collapse: { mode: 'expand', paths: [] },
      fields,
      rowHeight,
    })
    const pagedAddRow = pagedLayout.items.find((item) => item.type === 'addRow')
    expect(pagedAddRow.height).toBe(ADD_ROW_HEIGHT)
    expect(pagedAddRow.y).toBe(HEADER_HEIGHT + 2 * rowHeight)
  })

  test('buildLayout carries per-group aggregations onto header items', () => {
    const fields = [textField(1)]
    const layout = buildLayout({
      nodes: [
        {
          path: { field_1: 'A' },
          depth: 0,
          row_count: 2,
          aggregation_row_count: 1,
          aggregations: { field_2: 30 },
        },
        { path: { field_1: 'B' }, depth: 0, row_count: 1 },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })

    const headers = layout.items.filter((item) => item.type === 'header')
    expect(headers[0].aggregations).toStrictEqual({ field_2: 30 })
    expect(headers[0].rowCount).toBe(2)
    expect(headers[0].aggregationRowCount).toBe(1)
    expect(headers[1].aggregations).toBe(null)
    expect(headers[1].aggregationRowCount).toBe(1)
  })

  test('a nested add row retains the names of groups above the viewport', () => {
    const fields = [textField(1), textField(2)]
    const path = { field_1: 1, field_2: 2 }
    const layout = buildLayout({
      nodes: [
        {
          path: { field_1: 1 },
          depth: 0,
          row_count: 1,
          display: { field_1: { id: 1, value: 'Design' } },
        },
        {
          path,
          depth: 1,
          row_count: 1,
          display: { field_2: { id: 2, value: 'Ready' } },
        },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })
    const [item] = renderViewport({
      layout,
      sectionRows: new Map(),
      viewport: {
        scrollTop: layout.totalHeight - ADD_ROW_HEIGHT,
        clientHeight: ADD_ROW_HEIGHT,
      },
      fields,
    })
    expect(item).toMatchObject({
      type: 'addRow',
      path,
      display: { field_1: { value: 'Design' }, field_2: { value: 'Ready' } },
    })
  })

  test('renderViewport preserves header aggregations', () => {
    const fields = [textField(1)]
    const layout = buildLayout({
      nodes: [
        {
          path: { field_1: 'A' },
          depth: 0,
          row_count: 1,
          aggregation_row_count: 2,
          aggregations: { field_2: 5 },
        },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })

    const items = renderViewport({
      layout,
      sectionRows: new Map(),
      viewport: { scrollTop: 0, clientHeight: 1000 },
      fields,
    })

    const header = items.find((item) => item.type === 'header')
    expect(header.aggregations).toStrictEqual({ field_2: 5 })
    expect(header.aggregationRowCount).toBe(2)
  })

  test('buildLayout skips collapsed descendants', () => {
    const fields = [textField(1), textField(2)]
    const layout = buildLayout({
      nodes: [
        { path: { field_1: 'A' }, depth: 0, row_count: 3 },
        { path: { field_1: 'A', field_2: 'X' }, depth: 1, row_count: 2 },
        { path: { field_1: 'B' }, depth: 0, row_count: 1 },
        { path: { field_1: 'B', field_2: 'X' }, depth: 1, row_count: 1 },
      ],
      collapse: { mode: 'expand', paths: [{ field_1: 'A' }] },
      fields,
    })

    expect(
      layout.items.filter((item) => item.path.field_1 === 'A')
    ).toHaveLength(1)
    expect(layout.totalRowCount).toBe(1)
  })

  test('buildLayout collapses only the exact path in expand mode', () => {
    const fields = [textField(1), textField(2)]
    const layout = buildLayout({
      nodes: [
        { path: { field_1: 'A' }, depth: 0, row_count: 3 },
        { path: { field_1: 'A', field_2: 'X' }, depth: 1, row_count: 2 },
        { path: { field_1: 'A', field_2: 'Y' }, depth: 1, row_count: 1 },
      ],
      collapse: {
        mode: 'expand',
        paths: [{ field_1: 'A', field_2: 'X' }],
      },
      fields,
    })

    expect(
      layout.items.find((item) => item.path.field_1 === 'A').collapsed
    ).toBe(false)
    expect(
      layout.items.find((item) => item.path.field_2 === 'X').collapsed
    ).toBe(true)
    expect(
      layout.items.some(
        (item) => item.type === 'rowSection' && item.path.field_2 === 'Y'
      )
    ).toBe(true)
  })

  test('buildLayout expands path prefixes in collapse mode', () => {
    const fields = [textField(1), textField(2)]
    const layout = buildLayout({
      nodes: [
        { path: { field_1: 'A' }, depth: 0, row_count: 3 },
        { path: { field_1: 'A', field_2: 'X' }, depth: 1, row_count: 2 },
        { path: { field_1: 'A', field_2: 'Y' }, depth: 1, row_count: 1 },
      ],
      collapse: {
        mode: 'collapse',
        paths: [{ field_1: 'A', field_2: 'X' }],
      },
      fields,
    })

    expect(
      layout.items.find((item) => item.path.field_1 === 'A').collapsed
    ).toBe(false)
    expect(
      layout.items.find((item) => item.path.field_2 === 'X').collapsed
    ).toBe(false)
    expect(
      layout.items.some(
        (item) => item.type === 'rowSection' && item.path.field_2 === 'X'
      )
    ).toBe(true)
    expect(
      layout.items.some(
        (item) => item.type === 'rowSection' && item.path.field_2 === 'Y'
      )
    ).toBe(false)
  })

  test('visibleSectionsInViewport returns section-local ranges', () => {
    const fields = [textField(1)]
    const layout = buildLayout({
      nodes: [
        { path: { field_1: 'A' }, depth: 0, row_count: 5 },
        { path: { field_1: 'B' }, depth: 0, row_count: 3 },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })

    const ranges = visibleSectionsInViewport(
      layout,
      {
        scrollTop: HEADER_HEIGHT + 2 * ROW_HEIGHT,
        clientHeight: 5 * ROW_HEIGHT + ROW_HEIGHT + GROUP_GAP + HEADER_HEIGHT,
      },
      fields
    )

    expect(ranges).toEqual([
      expect.objectContaining({
        sectionKey: pathKey({ field_1: 'A' }, fields),
        startPosition: 2,
        endPosition: 5,
        firstGlobalRowOffset: 0,
      }),
      expect.objectContaining({
        sectionKey: pathKey({ field_1: 'B' }, fields),
        startPosition: 0,
        firstGlobalRowOffset: 5,
      }),
    ])
  })

  test('renderViewport renders rows and placeholders from section buckets', () => {
    const fields = [textField(1)]
    const layout = buildLayout({
      nodes: [{ path: { field_1: 'A' }, depth: 0, row_count: 3 }],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })
    const sectionRows = buildSectionRows(
      [{ path: { field_1: 'A' }, rows: [{ id: 1, field_1: 'A' }] }],
      fields
    )

    const items = renderViewport({
      layout,
      sectionRows,
      viewport: { scrollTop: 0, clientHeight: 1000 },
      fields,
    })

    expect(items.map((item) => item.type)).toEqual([
      'header',
      'row',
      'placeholder',
      'placeholder',
      'addRow',
    ])
    expect(items.find((item) => item.type === 'row').row.id).toBe(1)
  })

  test('top-level groups get a visual gap after the first group', () => {
    const fields = [textField(1)]
    const layout = buildLayout({
      nodes: [
        { path: { field_1: 'A' }, depth: 0, row_count: 1 },
        { path: { field_1: 'B' }, depth: 0, row_count: 1 },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })

    const bHeader = layout.items.find(
      (item) => item.type === 'header' && item.path.field_1 === 'B'
    )
    expect(bHeader.y).toBe(HEADER_HEIGHT + ROW_HEIGHT + ROW_HEIGHT + GROUP_GAP)
  })

  test('sibling sub-groups get a gap while a first child stays flush', () => {
    const fields = [textField(1), textField(2)]
    const layout = buildLayout({
      nodes: [
        { path: { field_1: 'A' }, depth: 0, row_count: 2 },
        { path: { field_1: 'A', field_2: 'X' }, depth: 1, row_count: 1 },
        { path: { field_1: 'A', field_2: 'Y' }, depth: 1, row_count: 1 },
      ],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })

    const headerFor = (value) =>
      layout.items.find(
        (item) => item.type === 'header' && item.path.field_2 === value
      )
    expect(headerFor('X').y).toBe(HEADER_HEIGHT)
    expect(headerFor('X').gapAbove).toBe(false)
    expect(headerFor('Y').y).toBe(
      2 * HEADER_HEIGHT + ROW_HEIGHT + ROW_HEIGHT + GROUP_GAP
    )
    expect(headerFor('Y').gapAbove).toBe(true)
  })

  test('the paged layout also separates sibling sub-groups with a gap', () => {
    const fields = [textField(1), textField(2)]
    const parentKey = pathKey({ field_1: 'A' }, fields)
    const leaf = (index, value) => ({
      path: { field_1: 'A', field_2: value },
      depth: 1,
      row_count: 1,
      sibling_index: index,
      row_offset: index,
    })
    const layout = buildLayout({
      pages: {
        '': {
          totalSiblingCount: 1,
          nodes: {
            0: {
              path: { field_1: 'A' },
              depth: 0,
              row_count: 2,
              children_count: 2,
              sibling_index: 0,
              row_offset: 0,
            },
          },
        },
        [parentKey]: {
          totalSiblingCount: 2,
          nodes: { 0: leaf(0, 'X'), 1: leaf(1, 'Y') },
        },
      },
      collapse: { mode: 'expand', paths: [] },
      fields,
      pageSize: 40,
    })

    const headerFor = (value) =>
      layout.items.find(
        (item) => item.type === 'header' && item.path.field_2 === value
      )
    expect(headerFor('X').gapAbove).toBe(false)
    expect(headerFor('Y').gapAbove).toBe(true)
    expect(headerFor('Y').y).toBe(
      2 * HEADER_HEIGHT + ROW_HEIGHT + ROW_HEIGHT + GROUP_GAP
    )
  })

  test('buildLayout supports sparse paged group data', () => {
    const fields = [textField(1)]
    const layout = buildLayout({
      pages: {
        '': {
          totalSiblingCount: 80,
          nodes: {
            40: {
              path: { field_1: 'Loaded' },
              depth: 0,
              row_count: 1,
              sibling_index: 40,
              row_offset: 40,
            },
          },
        },
      },
      collapse: { mode: 'collapse', paths: [{ field_1: 'Loaded' }] },
      fields,
      pageSize: 40,
    })

    expect(layout.items.map((item) => item.type)).toEqual([
      'groupPlaceholder',
      'header',
      'rowSection',
      'addRow',
      'groupPlaceholder',
    ])
    expect(layout.items.find((item) => item.type === 'rowSection')).toEqual(
      expect.objectContaining({
        absoluteRowOffset: 40,
        firstGlobalRowOffset: 0,
      })
    )
    expect(
      visibleGroupPagesInViewport(
        layout,
        { scrollTop: 0, clientHeight: HEADER_HEIGHT },
        40
      )
    ).toEqual([{ parentPath: {}, offset: 0, limit: 40 }])
  })

  test('visibleGroupDepthPageInViewport returns the global depth page offset', () => {
    const layout = {
      items: [
        { type: 'header', depth: 0, y: 0, height: HEADER_HEIGHT },
        {
          type: 'groupPlaceholder',
          parentPath: { field_1: 'A' },
          depth: 1,
          siblingStartIndex: 0,
          siblingEndIndex: 10,
          globalSiblingStartIndex: 0,
          y: HEADER_HEIGHT,
          height: 10 * HEADER_HEIGHT,
        },
        {
          type: 'header',
          depth: 0,
          y: 11 * HEADER_HEIGHT,
          height: HEADER_HEIGHT,
        },
        {
          type: 'groupPlaceholder',
          parentPath: { field_1: 'B' },
          depth: 1,
          siblingStartIndex: 0,
          siblingEndIndex: 100,
          globalSiblingStartIndex: 10,
          y: 12 * HEADER_HEIGHT,
          height: 100 * HEADER_HEIGHT,
        },
      ],
    }

    expect(
      visibleGroupDepthPageInViewport(
        layout,
        {
          scrollTop: 17 * HEADER_HEIGHT,
          clientHeight: HEADER_HEIGHT,
        },
        40
      )
    ).toEqual({
      depth: 1,
      offset: 0,
      limit: 40,
    })

    expect(
      visibleGroupDepthPageInViewport(
        layout,
        {
          scrollTop: 55 * HEADER_HEIGHT,
          clientHeight: HEADER_HEIGHT,
        },
        40
      )
    ).toEqual({
      depth: 1,
      offset: 40,
      limit: 40,
    })
  })

  test('visibleGroupDepthPageInViewport accounts for top-level group gaps', () => {
    const firstPageHeight = 40 * HEADER_HEIGHT + 39 * GROUP_GAP
    const secondPageHeight = 40 * HEADER_HEIGHT + 40 * GROUP_GAP
    const layout = {
      items: [
        {
          type: 'groupPlaceholder',
          parentPath: {},
          depth: 0,
          siblingStartIndex: 0,
          siblingEndIndex: 40,
          globalSiblingStartIndex: 0,
          y: 0,
          height: firstPageHeight,
        },
        {
          type: 'groupPlaceholder',
          parentPath: {},
          depth: 0,
          siblingStartIndex: 40,
          siblingEndIndex: 80,
          globalSiblingStartIndex: 40,
          y: firstPageHeight,
          height: secondPageHeight,
        },
      ],
    }

    expect(
      visibleGroupDepthPageInViewport(
        layout,
        {
          scrollTop:
            firstPageHeight + 35 * (HEADER_HEIGHT + GROUP_GAP) + GROUP_GAP,
          clientHeight: HEADER_HEIGHT,
        },
        40
      )
    ).toEqual({
      depth: 0,
      offset: 40,
      limit: 40,
    })
  })

  test('visibleGroupDepthPageInViewport counts hidden emptied leaf groups toward the depth offset', () => {
    const fields = [textField(1), textField(2)]
    const parentKey = pathKey({ field_1: 'A' }, fields)
    const leaf = (index, rowCount) => ({
      path: { field_1: 'A', field_2: `v${index}` },
      depth: 1,
      row_count: rowCount,
      sibling_index: index,
      row_offset: index,
    })
    const layout = buildLayout({
      pages: {
        '': {
          totalSiblingCount: 1,
          nodes: {
            0: {
              path: { field_1: 'A' },
              depth: 0,
              row_count: 3,
              children_count: 8,
              sibling_index: 0,
              row_offset: 0,
            },
          },
        },
        [parentKey]: {
          totalSiblingCount: 8,
          // Index 1 is optimistically emptied (row_count 0) and hidden, but it still
          // occupies a sibling slot the server counts, so the placeholder that follows
          // starts at global sibling index 4, not 3.
          nodes: {
            0: leaf(0, 1),
            1: leaf(1, 0),
            2: leaf(2, 1),
            3: leaf(3, 1),
          },
        },
      },
      collapse: { mode: 'expand', paths: [] },
      fields,
      pageSize: 4,
    })

    const placeholder = layout.items.find(
      (item) => item.type === 'groupPlaceholder'
    )
    expect(placeholder.siblingStartIndex).toBe(4)
    expect(placeholder.globalSiblingStartIndex).toBe(4)

    expect(
      visibleGroupDepthPageInViewport(
        layout,
        { scrollTop: placeholder.y, clientHeight: HEADER_HEIGHT },
        4
      )
    ).toEqual({ depth: 1, offset: 4, limit: 4 })
  })

  test('display values propagate from tree nodes into header items', () => {
    const fields = [textField(1)]
    const display = { field_1: [{ id: 10, name: 'Davide' }] }
    const layout = buildLayout({
      nodes: [{ path: { field_1: 'A' }, depth: 0, row_count: 1, display }],
      collapse: { mode: 'expand', paths: [] },
      fields,
    })

    const header = layout.items.find((item) => item.type === 'header')
    expect(header.display).toEqual(display)
  })

  test('display values survive the paged layout and the rendered viewport', () => {
    const fields = [textField(1)]
    const display = { field_1: [{ id: 10, name: 'Davide' }] }
    const layout = buildLayout({
      pages: {
        '': {
          totalSiblingCount: 1,
          nodes: {
            0: {
              path: { field_1: 'A' },
              depth: 0,
              row_count: 1,
              sibling_index: 0,
              row_offset: 0,
              display,
            },
          },
        },
      },
      collapse: { mode: 'expand', paths: [] },
      fields,
      pageSize: 40,
    })

    const layoutHeader = layout.items.find((item) => item.type === 'header')
    expect(layoutHeader.display).toEqual(display)

    const items = renderViewport({
      layout,
      sectionRows: buildSectionRows(
        [{ path: { field_1: 'A' }, rows: [] }],
        fields
      ),
      viewport: { scrollTop: 0, clientHeight: 1000 },
      fields,
    })
    const renderedHeader = items.find((item) => item.type === 'header')
    expect(renderedHeader.display).toEqual(display)
  })

  describe('column layout', () => {
    const fields = [textField(1), textField(2)]
    const nodes = [
      { path: { field_1: 'A' }, depth: 0, row_count: 3 },
      { path: { field_1: 'A', field_2: 'X' }, depth: 1, row_count: 2 },
      { path: { field_1: 'A', field_2: 'Y' }, depth: 1, row_count: 1 },
      { path: { field_1: 'B' }, depth: 0, row_count: 1 },
      { path: { field_1: 'B', field_2: 'X' }, depth: 1, row_count: 1 },
    ]
    const column = { mode: 'expand', paths: [] }

    test('emits spans and gap-free row sections, no headers or per-group add rows', () => {
      const layout = buildLayout({
        nodes,
        collapse: column,
        fields,
        layout: GROUP_BY_LAYOUT_COLUMN,
      })
      expect(layout.items.map((i) => i.type)).toEqual([
        'groupSpan',
        'groupSpan',
        'rowSection',
        'groupSpan',
        'rowSection',
        'groupSpan',
        'groupSpan',
        'rowSection',
        'addRow',
      ])
      const spans = layout.items.filter((i) => i.type === 'groupSpan')
      expect(spans.map((s) => [s.depth, s.y, s.height])).toEqual([
        [0, 0, 3 * ROW_HEIGHT],
        [1, 0, 2 * ROW_HEIGHT],
        [1, 2 * ROW_HEIGHT, ROW_HEIGHT],
        [0, 3 * ROW_HEIGHT, ROW_HEIGHT],
        [1, 3 * ROW_HEIGHT, ROW_HEIGHT],
      ])
      const addRow = layout.items.at(-1)
      expect(addRow).toMatchObject({
        type: 'addRow',
        path: {},
        y: 4 * ROW_HEIGHT,
        height: ADD_ROW_HEIGHT,
      })
      expect(layout.totalHeight).toBe(4 * ROW_HEIGHT + ADD_ROW_HEIGHT)
      expect(layout.geometry.headerHeight).toBe(0)
    })

    test('ignores collapse state', () => {
      const layout = buildLayout({
        nodes,
        fields,
        layout: GROUP_BY_LAYOUT_COLUMN,
        collapse: { mode: 'collapse', paths: [] },
      })
      expect(layout.items.filter((i) => i.type === 'rowSection')).toHaveLength(
        3
      )
    })

    test('sizes unloaded sibling ranges by one row per group', () => {
      const layout = buildLayout({
        pages: { '': { parentPath: {}, totalSiblingCount: 50, nodes: {} } },
        collapse: column,
        fields: [textField(1)],
        layout: GROUP_BY_LAYOUT_COLUMN,
        pageSize: 40,
      })
      const placeholders = layout.items.filter(
        (i) => i.type === 'groupPlaceholder'
      )
      expect(placeholders.map((p) => p.height)).toEqual([
        40 * ROW_HEIGHT,
        10 * ROW_HEIGHT,
      ])
      expect(
        visibleGroupDepthPageInViewport(
          layout,
          { scrollTop: 41 * ROW_HEIGHT, clientHeight: ROW_HEIGHT },
          40
        )
      ).toEqual({ depth: 0, offset: 40, limit: 40 })
    })

    test('uses the total row count to size sparse root group pages', () => {
      const layout = buildLayout({
        pages: {
          '': { parentPath: {}, totalSiblingCount: 1500, nodes: {} },
        },
        collapse: column,
        fields: [textField(1)],
        rootRowCount: 3000,
        layout: GROUP_BY_LAYOUT_COLUMN,
        pageSize: 40,
      })
      const placeholders = layout.items.filter(
        (item) => item.type === 'groupPlaceholder'
      )

      expect(placeholders).toHaveLength(Math.ceil(1500 / 40))
      expect(
        placeholders.reduce((height, item) => height + item.height, 0)
      ).toBe(3000 * ROW_HEIGHT)
      expect(layout.totalHeight).toBe(3000 * ROW_HEIGHT + ADD_ROW_HEIGHT)
    })

    test.each([0, 1])(
      'anchors sparse loaded groups between uneven gaps at depth %s',
      (depth) => {
        const parentPath = depth === 0 ? {} : { field_1: 'Parent' }
        const parentRowOffset = depth === 0 ? 0 : 20
        const groupField = `field_${depth + 1}`
        const groupFields = fields.slice(0, depth + 1)
        const makePage = (offset) =>
          Object.fromEntries(
            Array.from({ length: 40 }, (_, index) => {
              const position = offset + index
              return [
                position,
                {
                  path: { ...parentPath, [groupField]: `Group ${position}` },
                  depth,
                  row_count: position < 40 ? 1 : 100,
                  sibling_index: position,
                  row_offset:
                    parentRowOffset +
                    (position < 40 ? position : 40 + (position - 40) * 100),
                },
              ]
            })
          )
        const pages = {
          '': {
            parentPath: {},
            totalSiblingCount: 2,
            nodes: {
              0: {
                path: { field_1: 'Earlier' },
                depth: 0,
                row_count: 20,
                children_count: 1,
                row_offset: 0,
              },
              1: {
                path: parentPath,
                depth: 0,
                row_count: 8080,
                children_count: 160,
                row_offset: parentRowOffset,
              },
            },
          },
          [pathKey(parentPath, groupFields)]: {
            parentPath,
            totalSiblingCount: 160,
            nodes: makePage(0),
          },
        }
        const build = () =>
          buildLayout({
            pages,
            fields: groupFields,
            collapse: column,
            layout: GROUP_BY_LAYOUT_COLUMN,
            rootRowCount: parentRowOffset + 8080,
          })
        const viewport = {
          scrollTop: (parentRowOffset + 3980) * ROW_HEIGHT,
          clientHeight: 60 * ROW_HEIGHT,
        }
        expect(visibleGroupPagesInViewport(build(), viewport)).toEqual([
          { parentPath, offset: 80, limit: 40 },
        ])

        // Hydrating the estimated page must anchor it at its actual row offset.
        // Otherwise it covers this viewport incorrectly and refinement stops early.
        Object.assign(
          pages[pathKey(parentPath, groupFields)].nodes,
          makePage(80)
        )
        const layout = build()
        const firstLoadedSection = layout.items.find(
          (item) =>
            item.type === 'rowSection' && item.path[groupField] === 'Group 80'
        )
        expect(firstLoadedSection.y).toBe((parentRowOffset + 4040) * ROW_HEIGHT)
        expect(visibleGroupPagesInViewport(layout, viewport)).toEqual([
          { parentPath, offset: 40, limit: 40 },
        ])
        expect(layout.totalHeight).toBe(
          (parentRowOffset + 8080) * ROW_HEIGHT + ADD_ROW_HEIGHT
        )

        Object.assign(
          pages[pathKey(parentPath, groupFields)].nodes,
          makePage(40)
        )
        const hydratedLayout = build()
        const targetViewport = {
          scrollTop: (parentRowOffset + 4000) * ROW_HEIGHT,
          clientHeight: ROW_HEIGHT,
        }
        expect(visibleGroupPagesInViewport(hydratedLayout, viewport)).toEqual(
          []
        )
        const [section] = visibleSectionsInViewport(
          hydratedLayout,
          targetViewport,
          groupFields
        )
        expect(section.absoluteRowOffset + section.startPosition).toBe(
          parentRowOffset + 4000
        )
      }
    )

    test('reserves a loaded parent row span while its child page is sparse', () => {
      const layout = buildLayout({
        pages: {
          '': {
            parentPath: {},
            totalSiblingCount: 2,
            nodes: {
              0: {
                path: { field_1: 'A' },
                depth: 0,
                row_count: 100,
                children_count: 2,
                sibling_index: 0,
                row_offset: 0,
              },
              1: {
                path: { field_1: 'B' },
                depth: 0,
                row_count: 1,
                children_count: 1,
                sibling_index: 1,
                row_offset: 100,
              },
            },
          },
        },
        collapse: column,
        fields,
        layout: GROUP_BY_LAYOUT_COLUMN,
      })
      const [a, b] = layout.items.filter(
        (item) => item.type === 'groupSpan' && item.depth === 0
      )

      expect(b.y).toBe(a.y + a.height)
      expect(layout.totalHeight).toBe(101 * ROW_HEIGHT + ADD_ROW_HEIGHT)
      expect(
        visibleGroupPagesInViewport(
          layout,
          { scrollTop: 50 * ROW_HEIGHT, clientHeight: ROW_HEIGHT },
          40
        )
      ).toEqual([{ parentPath: { field_1: 'A' }, offset: 0, limit: 40 }])
    })

    test('distributes missing parent rows across multiple child placeholder pages', () => {
      const parentPath = { field_1: 'A' }
      const layout = buildLayout({
        pages: {
          '': {
            parentPath: {},
            totalSiblingCount: 1,
            nodes: {
              0: {
                path: parentPath,
                depth: 0,
                row_count: 100,
                children_count: 50,
                sibling_index: 0,
                row_offset: 0,
              },
            },
          },
          [pathKey(parentPath, fields)]: {
            parentPath,
            totalSiblingCount: 50,
            nodes: {
              0: {
                path: { ...parentPath, field_2: 'Loaded' },
                depth: 1,
                row_count: 10,
                sibling_index: 0,
                row_offset: 0,
              },
            },
          },
        },
        collapse: column,
        fields,
        pageSize: 40,
        layout: GROUP_BY_LAYOUT_COLUMN,
      })
      const placeholders = layout.items.filter(
        (item) => item.type === 'groupPlaceholder'
      )

      expect(placeholders).toHaveLength(2)
      expect(
        placeholders.reduce((height, item) => height + item.height, 0)
      ).toBe(90 * ROW_HEIGHT)
      expect(layout.totalHeight).toBe(100 * ROW_HEIGHT + ADD_ROW_HEIGHT)
    })

    test('uses the absolute row offset for identifiers after a sparse branch', () => {
      const bPath = { field_1: 'B' }
      const bLeafPath = { ...bPath, field_2: 'Only' }
      const layout = buildLayout({
        pages: {
          '': {
            parentPath: {},
            totalSiblingCount: 2,
            nodes: {
              0: {
                path: { field_1: 'A' },
                depth: 0,
                row_count: 100,
                children_count: 2,
                sibling_index: 0,
                row_offset: 0,
              },
              1: {
                path: bPath,
                depth: 0,
                row_count: 1,
                children_count: 1,
                sibling_index: 1,
                row_offset: 100,
              },
            },
          },
          [pathKey(bPath, fields)]: {
            parentPath: bPath,
            totalSiblingCount: 1,
            nodes: {
              0: {
                path: bLeafPath,
                depth: 1,
                row_count: 1,
                sibling_index: 0,
                row_offset: 100,
              },
            },
          },
        },
        collapse: column,
        fields,
        layout: GROUP_BY_LAYOUT_COLUMN,
      })
      const bSection = layout.items.find(
        (item) => item.type === 'rowSection' && item.path.field_1 === 'B'
      )
      const [renderedRow] = renderViewport({
        layout,
        sectionRows: buildSectionRows(
          [{ path: bLeafPath, rows: [{ id: 101 }] }],
          fields
        ),
        viewport: { scrollTop: bSection.y, clientHeight: ROW_HEIGHT },
        fields,
      }).filter((item) => item.type === 'row')

      expect(renderedRow.globalRowOffset).toBe(100)
    })

    test('marks only the last row of each group as a column boundary', () => {
      const f = [textField(1)]
      const groupedNodes = [
        { path: { field_1: 'A' }, depth: 0, row_count: 2 },
        { path: { field_1: 'B' }, depth: 0, row_count: 1 },
      ]
      const sectionRows = buildSectionRows(
        [
          { path: { field_1: 'A' }, rows: [{ id: 1 }, { id: 2 }] },
          { path: { field_1: 'B' }, rows: [{ id: 3 }] },
        ],
        f
      )
      const renderRows = (layout) =>
        renderViewport({
          layout,
          sectionRows,
          viewport: { scrollTop: 0, clientHeight: 1000 },
          fields: f,
        }).filter((item) => item.type === 'row')

      const columnRows = renderRows(
        buildLayout({
          nodes: groupedNodes,
          collapse: column,
          fields: f,
          layout: GROUP_BY_LAYOUT_COLUMN,
        })
      )
      expect(columnRows.map((item) => item.groupEnd)).toEqual([
        false,
        true,
        true,
      ])

      const sectionLayoutRows = renderRows(
        buildLayout({
          nodes: groupedNodes,
          collapse: column,
          fields: f,
          layout: GROUP_BY_LAYOUT_SECTION,
        })
      )
      expect(sectionLayoutRows.every((item) => item.groupEnd === false)).toBe(
        true
      )
    })

    test('renderViewport clips spans and renders unloaded ranges as one placeholder block', () => {
      const layout = buildLayout({
        pages: {
          '': {
            parentPath: {},
            totalSiblingCount: 3,
            nodes: {
              0: {
                path: { field_1: 'A' },
                depth: 0,
                row_count: 4,
                sibling_index: 0,
                row_offset: 0,
              },
            },
          },
        },
        collapse: column,
        fields: [textField(1)],
        layout: GROUP_BY_LAYOUT_COLUMN,
      })
      const items = renderViewport({
        layout,
        sectionRows: new Map(),
        fields: [textField(1)],
        viewport: { scrollTop: ROW_HEIGHT, clientHeight: 5 * ROW_HEIGHT },
      })
      expect(items[0]).toMatchObject({
        type: 'groupSpan',
        y: 0,
        height: 4 * ROW_HEIGHT,
      })
      expect(items.filter((i) => i.type === 'placeholder')).toHaveLength(3)
      expect(
        items.find((i) => i.type === 'groupRangePlaceholder')
      ).toMatchObject({ y: 4 * ROW_HEIGHT, height: 2 * ROW_HEIGHT })
      expect(items.some((i) => i.type === 'groupSkeleton')).toBe(false)
    })

    test('resolveGroupByRowMoveTarget ignores spans and resolves the end-of-group slot', () => {
      const f = [textField(1)]
      const rows = [{ id: 1 }, { id: 2 }]
      const layout = buildLayout({
        nodes: [{ path: { field_1: 'A' }, depth: 0, row_count: 2 }],
        collapse: column,
        fields: f,
        layout: GROUP_BY_LAYOUT_COLUMN,
      })
      const sectionRows = buildSectionRows(
        [{ path: { field_1: 'A' }, rows }],
        f
      )
      const common = {
        layout,
        sectionRows,
        fields: f,
        sourcePath: { field_1: 'A' },
        allowCrossGroup: false,
      }
      expect(
        resolveGroupByRowMoveTarget({ ...common, contentY: 5 })
      ).toMatchObject({ before: rows[0], position: 0 })
      expect(
        resolveGroupByRowMoveTarget({ ...common, contentY: 2 * ROW_HEIGHT - 3 })
      ).toMatchObject({ before: null, position: 2 })
    })

    test('section layout output is unchanged', () => {
      const section = buildLayout({ nodes, collapse: column, fields })
      const explicit = buildLayout({
        nodes,
        collapse: column,
        fields,
        layout: GROUP_BY_LAYOUT_SECTION,
      })
      expect(explicit.items).toEqual(section.items)
      expect(section.items.map((i) => i.type)).toContain('header')
      expect(section.items.some((i) => i.type === 'groupSpan')).toBe(false)
    })
  })
})

describe('pathFromKey', () => {
  test('rebuilds the path a key was made from', () => {
    const fields = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }]
    const path = {
      field_1: 'a:b\x1fc',
      field_2: null,
      field_3: [3, 1],
      field_4: false,
    }

    const rebuilt = pathFromKey(pathKey(path, fields))

    expect(rebuilt).toEqual({ ...path, field_3: [1, 3] })
    expect(pathKey(rebuilt, fields)).toBe(pathKey(path, fields))
  })

  test('keys an undefined group value like null so it can be rebuilt', () => {
    const fields = [{ id: 1 }]

    expect(pathKey({ field_1: undefined }, fields)).toBe(
      pathKey({ field_1: null }, fields)
    )
    expect(pathFromKey(pathKey({ field_1: undefined }, fields))).toEqual({
      field_1: null,
    })
  })

  test('returns the root path for an empty key', () => {
    expect(pathFromKey('')).toEqual({})
  })
})

describe('buildLayout cycle safety', () => {
  test('does not overflow the stack when a stale page resolves to its own key', () => {
    // Reproduces the "too much recursion" crash: a deleted mid group-by field leaves
    // the layout fields ([2, 4]) out of step with the keys baked into the still-present
    // pages, so pathKey truncates and the child page of {field_2: 'A'} resolves back to
    // its own key with a depth that never reaches maxDepth. Without a guard walkPage
    // recurses forever.
    const fields = [textField(2), textField(4)]
    const node = {
      path: { field_2: 'A' },
      depth: 0,
      children_count: 1,
      row_count: 2,
    }
    const pages = {
      '': { parentPath: {}, totalSiblingCount: 1, nodes: { 0: node } },
      [pathKey({ field_2: 'A' }, fields)]: {
        totalSiblingCount: 1,
        nodes: { 0: node },
      },
    }

    expect(() =>
      buildLayout({
        nodes: null,
        pages,
        collapse: { mode: 'expand', paths: [] },
        fields,
      })
    ).not.toThrow()
  })
})

describe('renderViewport group skeletons', () => {
  // Sibling groups are separated by a gap at every depth; a range starting at the
  // parent's first child has no gap above its first slot.
  const placeholderLayout = (depth, count) => ({
    items: [
      {
        type: 'groupPlaceholder',
        parentPath: {},
        depth,
        siblingStartIndex: 0,
        siblingEndIndex: count,
        y: 0,
        height: count * HEADER_HEIGHT + (count - 1) * GROUP_GAP,
      },
    ],
    totalHeight: count * HEADER_HEIGHT + (count - 1) * GROUP_GAP,
    totalRowCount: 0,
  })

  test('renders unloaded group placeholders as skeleton headers', () => {
    const items = renderViewport({
      layout: placeholderLayout(1, 3),
      sectionRows: new Map(),
      viewport: { scrollTop: 0, clientHeight: 1000 },
      fields: [textField(1), textField(2)],
    })
    const skeletons = items.filter((item) => item.type === 'groupSkeleton')
    expect(skeletons).toHaveLength(3)
    expect(skeletons.every((s) => s.depth === 1)).toBe(true)
    expect(skeletons.map((s) => s.y)).toEqual([
      0,
      HEADER_HEIGHT + GROUP_GAP,
      2 * (HEADER_HEIGHT + GROUP_GAP),
    ])
  })

  test('walks the skeleton through every nested level the group still has', () => {
    const items = renderViewport({
      layout: placeholderLayout(1, 4),
      sectionRows: new Map(),
      viewport: { scrollTop: 0, clientHeight: 1000 },
      fields: [textField(1), textField(2), textField(3)],
    })
    const skeletons = items.filter((item) => item.type === 'groupSkeleton')
    // 3 levels (maxDepth 2) with the placeholder at depth 1, so the staircase cycles
    // through the remaining levels 1 and 2.
    expect(skeletons.map((s) => s.depth)).toEqual([1, 2, 1, 2])
  })

  test('clips skeletons to the viewport instead of rendering the whole range', () => {
    const items = renderViewport({
      layout: placeholderLayout(0, 500),
      sectionRows: new Map(),
      viewport: { scrollTop: 0, clientHeight: 2 * HEADER_HEIGHT },
      fields: [textField(1)],
    })
    const skeletons = items.filter((item) => item.type === 'groupSkeleton')
    expect(skeletons.length).toBeGreaterThan(0)
    expect(skeletons.length).toBeLessThanOrEqual(3)
  })
})
