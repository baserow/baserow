<template>
  <div ref="root" class="docs-block-handle">
    <template v-if="hover">
      <button
        ref="handle"
        type="button"
        draggable="true"
        class="docs-block-handle__grip"
        :class="{ 'docs-block-handle__grip--active': menuOpen }"
        :style="{ left: `${hover.left}px`, top: `${hover.top}px` }"
        :aria-label="$t('docsBlockHandle.options')"
        aria-haspopup="menu"
        :aria-expanded="menuOpen"
        @click="toggleMenu"
        @dragstart="onDragStart"
        @dragend="onDragEnd"
      ></button>
      <div
        v-if="menuOpen"
        ref="menuList"
        role="menu"
        class="docs-slash-menu docs-block-handle__menu"
        :aria-label="$t('docsBlockHandle.options')"
        :style="{
          left: `${hover.left + 24}px`,
          top: `${hover.top - menuShift}px`,
        }"
        @keydown="onMenuKeyDown"
      >
        <button
          type="button"
          role="menuitem"
          class="docs-slash-menu__item"
          @mousedown.prevent
          @click="run(duplicateBlock)"
        >
          <i class="docs-slash-menu__icon iconoir-copy" aria-hidden="true"></i>
          {{ $t('docsBlockHandle.duplicate') }}
        </button>
        <button
          type="button"
          role="menuitem"
          class="docs-slash-menu__item docs-table-menu__item--danger"
          @mousedown.prevent
          @click="run(deleteBlock)"
        >
          <i class="docs-slash-menu__icon iconoir-bin" aria-hidden="true"></i>
          {{ $t('docsBlockHandle.delete') }}
        </button>
        <div
          v-if="turnIntoTypes.length"
          role="group"
          :aria-labelledby="`${id}-turn-into`"
        >
          <div :id="`${id}-turn-into`" class="docs-block-handle__label">
            {{ $t('docsBlockHandle.turnInto') }}
          </div>
          <button
            v-for="type in turnIntoTypes"
            :key="type.key"
            type="button"
            role="menuitem"
            class="docs-slash-menu__item"
            @mousedown.prevent
            @click="run((state, pos) => turnInto(state, pos, type.key))"
          >
            <i
              class="docs-slash-menu__icon"
              :class="type.icon"
              aria-hidden="true"
            ></i>
            {{ type.label }}
          </button>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  useId,
  watch,
} from 'vue'
import { useNuxtApp } from '#imports'
import { NodeSelection } from '@tiptap/pm/state'

import {
  deleteBlock,
  duplicateBlock,
  getBlockTypeKey,
  turnInto,
} from '@baserow/modules/docs/editor/blockActions'
import { getTurnIntoTypes } from '@baserow/modules/docs/editor/slashCommands'
import { onMenuKeyDown } from '@baserow/modules/docs/editor/tableActions'

const props = defineProps({
  editor: { type: Object, required: true },
})

// Tells the editor when the menu is open, so it can hide the formatting menu.
const emit = defineEmits(['menu-open'])

const { $i18n } = useNuxtApp()
const id = useId()
const root = ref(null)
const menuList = ref(null)
// Where the grip goes, relative to `root`, for the hovered top level block.
const hover = ref(null)
const menuOpen = ref(false)
// How far the menu moves up to fit above the bottom of the window.
const menuShift = ref(0)
// The position and DOM of the hovered top level block. Not reactive: `hover`
// holds what the template needs.
let block = null

watch(menuOpen, (value) => emit('menu-open', value))

// Only the types this block can become, without its own type.
const turnIntoTypes = computed(() => {
  if (!menuOpen.value || !block) return []
  const node = props.editor.state.doc.nodeAt(block.pos)
  const key = node && getBlockTypeKey(node)
  if (!key) return []
  return getTurnIntoTypes($i18n).filter(
    (type) =>
      type.key !== key && turnInto(props.editor.state, block.pos, type.key)
  )
})

// The top level blocks with their DOM, in page order.
function blocks() {
  const { state, view } = props.editor
  const result = []
  state.doc.forEach((node, pos) => {
    const dom = view.nodeDOM(pos)
    if (dom instanceof HTMLElement) result.push({ pos, dom })
  })
  return result
}

// Lines the grip up with the first line of the block, or the top of a table.
function measure() {
  if (!block?.dom.isConnected || !root.value) {
    block = null
    hover.value = null
    menuOpen.value = false
    return
  }
  const base = root.value.getBoundingClientRect()
  const target = block.dom.querySelector(':scope > table') ?? block.dom
  const rect = target.getBoundingClientRect()
  const style = getComputedStyle(target)
  const lineHeight = parseFloat(style.lineHeight) || 26
  const offset = parseFloat(style.paddingTop) + parseFloat(style.borderTopWidth)
  hover.value = {
    // Left of the table row grips, which sit on the table's edge.
    left: rect.left - base.left - 32,
    top:
      rect.top -
      base.top +
      (offset || 0) +
      Math.min(rect.height, lineHeight) / 2 -
      12,
  }
}

// Follows the block at the pointer's height, so the grip stays while the
// pointer moves left onto it.
function onMouseMove(event) {
  if (menuOpen.value || props.editor.view.dragging) return
  if (root.value.contains(event.target)) return
  const found = blocks().find(({ dom }) => {
    const rect = dom.getBoundingClientRect()
    return event.clientY >= rect.top && event.clientY <= rect.bottom
  })
  if (found && (found.dom !== block?.dom || found.pos !== block?.pos)) {
    block = found
    measure()
  }
}

function onMouseLeave() {
  if (!menuOpen.value && !props.editor.view.dragging) {
    block = null
    hover.value = null
  }
}

// Blocks move when someone types above them, so the grip follows.
function onUpdate() {
  if (!block) return
  const found = blocks().find(({ dom }) => dom === block.dom)
  if (found) block = found
  measure()
}

function selectBlock() {
  const { state, view } = props.editor
  view.dispatch(
    state.tr.setSelection(NodeSelection.create(state.doc, block.pos))
  )
}

async function toggleMenu(event) {
  if (menuOpen.value) {
    menuOpen.value = false
    return
  }
  if (!block) return
  // Highlights the block the menu acts on.
  selectBlock()
  menuShift.value = 0
  menuOpen.value = true
  await nextTick()
  const rect = menuList.value?.getBoundingClientRect()
  if (rect) {
    const overflow = rect.bottom - window.innerHeight + 8
    menuShift.value = Math.max(0, Math.min(overflow, rect.top - 8))
  }
  // From the keyboard the focus goes to the first item.
  if (event.detail === 0) {
    menuList.value?.querySelector('[role="menuitem"]')?.focus()
  }
}

function run(action) {
  const { state, view } = props.editor
  menuOpen.value = false
  const tr = block && state.doc.nodeAt(block.pos) && action(state, block.pos)
  if (tr) view.dispatch(tr.scrollIntoView())
  view.focus()
}

// Drags the block like ProseMirror drags a selected node: the editor shows the
// drop cursor, and on drop moves the block, also if others edit meanwhile.
function onDragStart(event) {
  if (!block) return
  menuOpen.value = false
  selectBlock()
  const { view } = props.editor
  const selection = view.state.selection
  const slice = selection.content()
  const { dom, text } = view.serializeForClipboard(slice)
  event.dataTransfer.clearData()
  event.dataTransfer.setData('text/html', dom.innerHTML)
  event.dataTransfer.setData('text/plain', text)
  event.dataTransfer.effectAllowed = 'copyMove'
  event.dataTransfer.setDragImage(block.dom, 0, 0)
  view.dragging = { slice, move: true, node: selection }
}

function onDragEnd() {
  // ProseMirror clears this on drop, but not when the drop is elsewhere.
  props.editor.view.dragging = null
  block = null
  hover.value = null
}

function onDocumentMouseDown(event) {
  if (menuOpen.value && !root.value.contains(event.target)) {
    menuOpen.value = false
  }
}

function onKeyDown(event) {
  if (event.key === 'Escape' && menuOpen.value) {
    event.preventDefault()
    event.stopPropagation()
    menuOpen.value = false
    props.editor.commands.focus()
  }
}

let body = null
onMounted(() => {
  body = root.value.closest('.docs-page__body')
  body.addEventListener('mousemove', onMouseMove)
  body.addEventListener('mouseleave', onMouseLeave)
  document.addEventListener('mousedown', onDocumentMouseDown)
  document.addEventListener('keydown', onKeyDown, true)
  props.editor.on('update', onUpdate)
})

onBeforeUnmount(() => {
  body.removeEventListener('mousemove', onMouseMove)
  body.removeEventListener('mouseleave', onMouseLeave)
  document.removeEventListener('mousedown', onDocumentMouseDown)
  document.removeEventListener('keydown', onKeyDown, true)
  props.editor.off('update', onUpdate)
})
</script>
