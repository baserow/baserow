import _ from 'lodash'

export const ROW_HEIGHT = 24
export const GROUP_GAP = 8

// The browser clamps the height of very tall elements. Keep a smaller
// physical scroll range even when nested array indexes share millions of rows.
export const MAX_SCROLL_HEIGHT = 8_000_000

// Search shares matching descendants between indexes. Keep this layout
// independent of the viewport and never resolve sample values here.
export function buildExplorerTree({
  nodes,
  openNodes,
  searching,
  indexCounts,
  allLabel,
}) {
  const tree = { rows: [], height: 0 }
  const branches = new Map()
  // Preserve individually expanded index batches. Only their ancestors
  // need a custom layout instead of the default shared branch.
  const expanded = new Set()
  if (searching) {
    for (const path of indexCounts.keys()) {
      for (let i = path.indexOf('.'); i !== -1; i = path.indexOf('.', i + 1)) {
        expanded.add(path.slice(0, i))
      }
    }
  }

  const visit = (list, node, path, searchPath, depth, isIndex = false) => {
    if (searching && !openNodes.has(searchPath)) return
    const isOpen =
      depth === 0 || openNodes.has(path) || openNodes.has(searchPath)
    const row = { key: path, node, path, depth, isOpen, top: list.height }
    list.rows.push(row)
    list.height += ROW_HEIGHT
    if (!isOpen || !node.nodes?.length) return

    if (node.type !== 'array') {
      const share =
        isIndex && searching && (list !== tree || !expanded.has(path))
      if (share && branches.has(searchPath)) {
        row.branch = branches.get(searchPath)
        list.height += row.branch.height
        return
      }
      const children = share ? { rows: [], height: 0 } : list
      for (const child of node.nodes) {
        const key = child.identifier || child.name
        visit(
          children,
          child,
          share ? key : `${path}.${key}`,
          `${searchPath}.${key}`,
          depth + 1
        )
      }
      if (share) {
        branches.set(searchPath, children)
        row.branch = children
        list.height += children.height
      }
      return
    }

    const count = list === tree ? (indexCounts.get(path) ?? 3) : 3
    const indexedPath = `${searchPath}.__any__`
    for (let i = -1; i < count; i++) {
      const identifier = i === -1 ? '*' : String(i)
      const index = {
        nodes: node.nodes,
        identifier,
        name: i === -1 ? `[${allLabel}]` : identifier,
        type: i === -1 ? undefined : node.node_type,
      }
      visit(list, index, `${path}.${identifier}`, indexedPath, depth + 1, true)
    }
    list.rows.push({
      key: `more:${path}`,
      path,
      count,
      more: count + 10 - (count % 10),
      depth: depth + 1,
      top: list.height,
    })
    list.height += ROW_HEIGHT
  }

  for (const root of nodes || []) {
    const path = root.identifier || root.name
    const before = tree.height
    visit(tree, root, path, path, 0)
    if (tree.height !== before) tree.height += GROUP_GAP
  }
  return tree
}

export function visibleExplorerRows(tree, start, end) {
  const visible = []
  // A branch stores relative paths and offsets. Skip whole ranges before
  // constructing concrete paths for just the indexes in the viewport.
  const collect = (rows, prefix = '', offset = 0) => {
    const first = _.sortedIndexBy(rows, { top: start - offset }, 'top')
    for (let i = Math.max(0, first - 1); i < rows.length; i++) {
      const row = rows[i]
      const top = offset + row.top
      if (top >= end) break
      const path = prefix + row.path
      if (top >= start) {
        visible.push(
          prefix ? { ...row, key: prefix + row.key, path, top } : row
        )
      }
      if (row.branch && top + ROW_HEIGHT + row.branch.height > start) {
        collect(row.branch.rows, path + '.', top + ROW_HEIGHT)
      }
    }
  }
  collect(tree.rows)
  return visible
}

// A scrollbar jump (including End) maps onto the entire logical tree.
// Small movements keep their exact pixel distance. Recenter the physical
// window near an edge so scrolling can continue without skipping any rows.
export function scrollWindow(height, viewport, previous, top) {
  const extra = height - MAX_SCROLL_HEIGHT
  if (extra <= 0) return { top, offset: 0 }

  const limit = MAX_SCROLL_HEIGHT - viewport
  const delta = top - previous.top
  if (Math.abs(delta) >= viewport || top <= 0 || top >= limit) {
    return { top, offset: Math.round(extra * _.clamp(top / limit, 0, 1)) }
  }

  const logical = previous.offset + top
  const offset =
    (delta < 0 && top < viewport) || (delta > 0 && top > limit - viewport)
      ? _.clamp(Math.round(logical - limit / 2), 0, extra)
      : previous.offset
  return { top: logical - offset, offset }
}
