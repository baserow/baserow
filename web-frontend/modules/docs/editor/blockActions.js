import { Fragment } from '@tiptap/pm/model'
import { Selection, TextSelection } from '@tiptap/pm/state'

/**
 * The block types the drag handle menu can turn a block into, in menu order.
 */
export const getTurnIntoTypes = (i18n) => [
  {
    key: 'paragraph',
    label: i18n.t('docsSlashMenu.text'),
    icon: 'baserow-icon-paragraph',
  },
  {
    key: 'heading1',
    label: i18n.t('docsSlashMenu.heading1'),
    icon: 'baserow-icon-heading-1',
  },
  {
    key: 'heading2',
    label: i18n.t('docsSlashMenu.heading2'),
    icon: 'baserow-icon-heading-2',
  },
  {
    key: 'heading3',
    label: i18n.t('docsSlashMenu.heading3'),
    icon: 'baserow-icon-heading-3',
  },
  {
    key: 'bulletList',
    label: i18n.t('docsSlashMenu.bulletList'),
    icon: 'iconoir-list',
  },
  {
    key: 'orderedList',
    label: i18n.t('docsSlashMenu.orderedList'),
    icon: 'baserow-icon-ordered-list',
  },
  {
    key: 'taskList',
    label: i18n.t('docsSlashMenu.taskList'),
    icon: 'iconoir-task-list',
  },
  {
    key: 'blockquote',
    label: i18n.t('docsSlashMenu.quote'),
    icon: 'iconoir-quote',
  },
  {
    key: 'callout',
    label: i18n.t('docsSlashMenu.callout'),
    icon: 'iconoir-light-bulb',
  },
  {
    key: 'toggle',
    label: i18n.t('docsSlashMenu.toggle'),
    icon: 'iconoir-nav-arrow-right',
  },
  {
    key: 'codeBlock',
    label: i18n.t('docsSlashMenu.code'),
    icon: 'iconoir-code',
  },
]

const CONTAINERS = ['blockquote', 'callout']
const LISTS = {
  bulletList: 'listItem',
  orderedList: 'listItem',
  taskList: 'taskItem',
}

/**
 * @return The `getTurnIntoTypes` key of a block, or null if it can't be turned
 * into another type, like a table.
 */
export function getBlockTypeKey(node) {
  const name = node.type.name
  if (name === 'heading') return `heading${node.attrs.level}`
  if (name === 'paragraph' || name === 'toggle' || name === 'codeBlock') {
    return name
  }
  return CONTAINERS.includes(name) || LISTS[name] ? name : null
}

const lines = (schema, text) =>
  text
    .split('\n')
    .map((line) =>
      schema.nodes.paragraph.create(null, line ? schema.text(line) : null)
    )

/**
 * The blocks a block holds, with lists, quotes, callouts and toggles opened up
 * and code split into lines, so they can be put together as another type.
 */
function toBlocks(node, schema) {
  const name = node.type.name
  let blocks = [node]
  if (LISTS[name]) {
    blocks = []
    node.forEach((item) => item.forEach((child) => blocks.push(child)))
  } else if (CONTAINERS.includes(name)) {
    blocks = [...node.content.content]
  } else if (name === 'toggle') {
    blocks = [
      schema.nodes.paragraph.create(null, node.firstChild.content),
      ...node.lastChild.content.content,
    ]
  }
  return blocks.flatMap((block) =>
    block.type.name === 'codeBlock' ? lines(schema, block.textContent) : [block]
  )
}

function fromBlocks(key, blocks, schema) {
  const { nodes } = schema
  const level = key.match(/^heading(\d)$/)?.[1]
  if (key === 'paragraph' || level) {
    const type = level ? nodes.heading : nodes.paragraph
    const attrs = level ? { level: Number(level) } : null
    return blocks.map((block) =>
      block.isTextblock ? type.create(attrs, block.content) : block
    )
  }
  if (LISTS[key]) {
    // Each line starts an item, other blocks go into the item above them.
    const items = []
    for (const block of blocks) {
      if (block.isTextblock) {
        items.push([nodes.paragraph.create(null, block.content)])
      } else if (items.length) {
        items[items.length - 1].push(block)
      } else {
        items.push([nodes.paragraph.create(), block])
      }
    }
    const itemType = nodes[LISTS[key]]
    return [
      nodes[key].create(
        null,
        items.map((c) => itemType.create(null, c))
      ),
    ]
  }
  if (CONTAINERS.includes(key)) {
    return [nodes[key].create(null, blocks)]
  }
  if (key === 'toggle') {
    const [first, ...rest] = blocks
    const summary = first?.isTextblock ? first.content : null
    const content = summary ? rest : blocks
    return [
      nodes.toggle.create(null, [
        nodes.toggleSummary.create(null, summary),
        nodes.toggleContent.create(
          null,
          content.length ? content : nodes.paragraph.create()
        ),
      ]),
    ]
  }
  if (key === 'codeBlock') {
    const text = blocks.map((block) => block.textContent).join('\n')
    return [nodes.codeBlock.create(null, text ? schema.text(text) : null)]
  }
  return null
}

/**
 * Turns the block at `pos` into the `getTurnIntoTypes` type `key`, keeping its
 * text, and puts the cursor at the end of its first line.
 *
 * @return The transaction, or null if the block can't become that type there.
 */
export function turnInto(state, pos, key) {
  const node = state.doc.nodeAt(pos)
  if (!node || !getBlockTypeKey(node) || getBlockTypeKey(node) === key) {
    return null
  }
  let fragment
  try {
    const result = fromBlocks(key, toBlocks(node, state.schema), state.schema)
    fragment = Fragment.from(result)
    // `create` doesn't check the content, such as marks code can't have.
    result.forEach((block) => block.check())
  } catch {
    return null
  }
  const $pos = state.doc.resolve(pos)
  const index = $pos.index()
  if (!$pos.parent.canReplace(index, index + 1, fragment)) {
    return null
  }
  const tr = state.tr.replaceWith(pos, pos + node.nodeSize, fragment)
  let cursor = null
  tr.doc.nodesBetween(pos, pos + fragment.size, (child, childPos) => {
    if (cursor === null && child.isTextblock) {
      cursor = childPos + 1 + child.content.size
    }
    return cursor === null
  })
  if (cursor !== null) {
    tr.setSelection(TextSelection.create(tr.doc, cursor))
  }
  return tr
}

/** Adds a copy of the block at `pos` right after it. */
export function duplicateBlock(state, pos) {
  const node = state.doc.nodeAt(pos)
  const tr = state.tr.insert(pos + node.nodeSize, node)
  // Moves to the copy, like Notion.
  return tr.setSelection(Selection.near(tr.doc.resolve(pos + node.nodeSize)))
}

/** Removes the block at `pos`. */
export function deleteBlock(state, pos) {
  const node = state.doc.nodeAt(pos)
  return state.tr.delete(pos, pos + node.nodeSize)
}
