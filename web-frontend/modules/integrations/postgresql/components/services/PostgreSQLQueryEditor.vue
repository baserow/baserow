<template>
  <div class="postgresql-query-editor">
    <div
      ref="surface"
      class="postgresql-query-editor__code"
      @mousedown="onSurfaceMouseDown"
    >
      <EditorContent :editor="editor" />
    </div>
    <!-- Inside the border of the editor, under the SQL. -->
    <slot name="footer" />
    <FormulaInputExplorerContext
      v-if="isFocused"
      ref="explorer"
      :nodes-hierarchy="nodesHierarchy"
      :node-selected="selectedPath"
      :reveal-node="selectedPath ? { type: 'data', path: selectedPath } : null"
      mode="simple"
      :enabled-modes="['simple']"
      @node-selected="insertData"
      @mousedown="editor.commands.handleContextMouseDown()"
    />
  </div>
</template>

<script>
import { computed } from 'vue'
import { Editor, EditorContent, Node, VueNodeViewRenderer } from '@tiptap/vue-3'
import { Document } from '@tiptap/extension-document'
import { Text } from '@tiptap/extension-text'
import { Placeholder } from '@tiptap/extension-placeholder'
import { History } from '@tiptap/extension-history'
import { CodeBlockLowlight } from '@tiptap/extension-code-block-lowlight'
import { createLowlight } from 'lowlight'
import pgsql from 'highlight.js/lib/languages/pgsql'
import CodeAutoIndentExtension from '@baserow/modules/core/editor/codeAutoIndentExtension'
import { Extension } from '@tiptap/core'
import { ContextManagementExtension } from '@baserow/modules/core/components/formula/extensions/ContextManagementExtension'
import FormulaInputExplorerContext from '@baserow/modules/core/components/formula/FormulaInputExplorerContext'
import { toFormulaStringLiteral } from '@baserow/modules/core/formula'
import PostgreSQLQueryValueChip from '@baserow/modules/integrations/postgresql/components/services/PostgreSQLQueryValueChip'
import {
  expectsValue,
  joinQuery,
  nextValueKey,
  placeholderNames,
  splitQuery,
  valuesInText,
} from '@baserow/modules/integrations/postgresql/postgresqlQuery'
import { uuid } from '@baserow/modules/core/utils/string'

const lowlight = createLowlight({ pgsql })

const QueryDocument = Document.extend({ content: 'codeBlock' })

// The code block holds the values between its text.
const QueryCodeBlock = CodeBlockLowlight.extend({
  content: '(text | postgresqlQueryValue)*',
})

/**
 * A value in the query. It's one character to the highlighting, so the text
 * after it keeps its colors.
 */
const QueryValueNode = Node.create({
  name: 'postgresqlQueryValue',
  group: 'inline',
  inline: true,
  atom: true,
  // The arrows step over it, so typing next to it never replaces it.
  selectable: false,
  addAttributes() {
    return { key: { default: null } }
  },
  extendNodeSchema(extension) {
    return extension.name === 'postgresqlQueryValue'
      ? { leafText: () => '0' }
      : {}
  },
  parseHTML() {
    return [{ tag: 'span[data-postgresql-query-value]' }]
  },
  renderHTML({ HTMLAttributes }) {
    return ['span', { ...HTMLAttributes, 'data-postgresql-query-value': '' }]
  },
  renderText({ node }) {
    return `:${node.attrs.key}`
  },
  addNodeView() {
    return VueNodeViewRenderer(PostgreSQLQueryValueChip)
  },
})

// The context management of the formula input calls this command when it
// opens or closes the explorer: it lets go of the selected value.
const UnselectValueExtension = Extension.create({
  name: 'unselectValue',
  addOptions() {
    return { unselect: () => {} }
  },
  addCommands() {
    return {
      unselectNode: () => () => {
        this.options.unselect()
        return true
      },
    }
  },
})

/**
 * The editor of the SQL of a PostgreSQL query, which works like a formula
 * input: while it's focused the data explorer is open, and the data picked in
 * it is a value at the cursor, shown as a chip. A value's formula is never
 * written into the SQL: the query keeps a `:key` placeholder where it sits, and
 * the formula is the parameter of that key, sent apart from the SQL when the
 * query runs. Clicking a value selects it, so the data picked next replaces it.
 */
export default {
  name: 'PostgreSQLQueryEditor',
  components: { EditorContent, FormulaInputExplorerContext },
  inject: {
    // What the formulas can read, provided by the application, e.g. by the
    // data source form of the builder.
    formulaData: { default: null },
  },
  provide() {
    return {
      nodesHierarchy: computed(() => this.nodesHierarchy),
      queryValues: computed(() => this.valuesByKey),
      valuesInText: computed(() => this.textValueKeys),
      selectedValue: computed(() => this.selectedKey),
      selectValue: (key) => {
        this.selectedKey = key
      },
    }
  },
  props: {
    query: { type: String, default: '' },
    /** The parameters of the query, as `{ key, value, id }`. */
    parameters: { type: Array, default: () => [] },
    placeholder: { type: String, default: '' },
    label: { type: String, default: '' },
  },
  emits: ['update:query', 'update:parameters'],
  data() {
    return { editor: null, isFocused: false, selectedKey: null }
  },
  computed: {
    /** The values inside a string or a comment, where they'd be text. */
    textValueKeys() {
      return valuesInText(
        this.query,
        this.parameters.map(({ key }) => key)
      )
    },
    valuesByKey() {
      return Object.fromEntries(
        this.parameters.map((parameter) => [parameter.key, parameter.value])
      )
    },
    /**
     * The data the explorer offers: the same as a formula input of a data
     * source, without the functions, which the SQL has of its own.
     */
    nodesHierarchy() {
      const nodes = this.formulaData?.getNodes() || []
      return nodes.length
        ? [
            {
              name: this.$t('runtimeFormulaTypes.formulaTypeData'),
              type: 'data',
              icon: 'iconoir-database',
              nodes,
            },
          ]
        : []
    },
    /** The path of the data of the selected value, revealed in the explorer. */
    selectedPath() {
      const formula = this.valuesByKey[this.selectedKey]?.formula || ''
      const match = formula.match(/^get\('((?:[^'\\]|\\.)*)'\)$/)
      return match ? match[1].replace(/\\(.)/g, '$1') : null
    },
  },
  watch: {
    query(query) {
      if (this.editor && query !== this.getQuery()) {
        this.editor.commands.setContent(this.toContent(query), {
          emitUpdate: false,
          parseOptions: { preserveWhitespace: 'full' },
        })
      }
    },
  },
  created() {
    // The parameters of the values taken out of the query, by key, so undoing
    // their removal brings their data back with them.
    this.removedParameters = {}
    this.mouseDown = false
    // Where the explorer is, from the editor, while it's open.
    this.explorerOffset = null
    // Whether the explorer is hidden because the query is being typed.
    this.typing = false
    // The row of the explorer the arrows are on, and whether data was picked.
    this.activeRow = null
    this.picked = false
  },
  mounted() {
    this.editor = new Editor({
      editorProps: {
        attributes: {
          role: 'textbox',
          'aria-label': this.label,
          'aria-multiline': 'true',
          spellcheck: 'false',
        },
        handleKeyDown: (view, event) => {
          if (event.key === 'Escape' && this.isFocused && !this.typing) {
            this.hideExplorerWhileTyping()
            // Only the explorer closes, not the modal around the editor.
            view.dom.addEventListener(
              'keyup',
              (keyup) => keyup.key === 'Escape' && keyup.stopPropagation(),
              { once: true }
            )
            return true
          }
          return this.handleExplorerKey(event)
        },
      },
      extensions: [
        QueryDocument,
        Text,
        QueryValueNode,
        Placeholder.configure({ placeholder: this.placeholder }),
        CodeAutoIndentExtension,
        History.configure({ depth: 100 }),
        QueryCodeBlock.configure({
          lowlight,
          defaultLanguage: 'pgsql',
          exitOnTripleEnter: false,
          exitOnArrowDown: false,
          HTMLAttributes: { class: 'code-editor__code-wrapper' },
        }),
        UnselectValueExtension.configure({
          unselect: () => {
            this.selectedKey = null
          },
        }),
        ContextManagementExtension.configure({
          getState: () => ({
            isFocused: this.isFocused,
            disabled: false,
            readOnly: false,
          }),
          setFocused: (value) => {
            this.isFocused = value
          },
          getRootEl: () => this.$el,
          getContextEl: () => this.$refs.explorer?.getTeleportedElement(),
          showExplorerContextMenu: () => {
            this.$nextTick(() => {
              // Shown once the mouse is up: shown under the pointer, it would
              // take the click from the editor and close.
              if (this.isFocused && !this.mouseDown && !this.typing) {
                // Opened from the editor, so clicks in it keep it open, and
                // placed under the caret where it opened: typing doesn't
                // move it.
                if (!this.explorerOffset) {
                  this.explorerOffset = this.caretOffset()
                }
                const { top, left } = this.explorerOffset
                this.$refs.explorer?.show(
                  this.$refs.surface,
                  'over-bottom',
                  'left',
                  top + 6,
                  left
                )
              }
            })
          },
          hideContextMenu: () => {
            this.explorerOffset = null
            this.setActiveRow(null)
            this.typing = false
            this.$refs.explorer?.hide()
          },
        }),
      ],
      content: this.toContent(this.query),
      onUpdate: () => {
        // While typing, the explorer is shown at the caret where a value can
        // go, like after `=` or `LIMIT`, and hidden anywhere else. A click in
        // the editor shows it anywhere.
        if (this.isFocused) {
          if (this.caretExpectsValue()) {
            if (this.typing) {
              this.typing = false
              this.explorerOffset = null
            }
          } else {
            this.hideExplorerWhileTyping()
          }
        }
        this.emitQuery()
      },
    })
  },
  beforeUnmount() {
    window.removeEventListener('mouseup', this.onWindowMouseUp)
    this.editor?.destroy()
  },
  methods: {
    toContent(query) {
      const keys = this.parameters.map((parameter) => parameter.key)
      return {
        type: 'doc',
        content: [
          {
            type: 'codeBlock',
            attrs: { language: 'pgsql' },
            content: splitQuery(query, keys)
              .filter((piece) => piece.key || piece.text)
              .map((piece) =>
                piece.key
                  ? { type: 'postgresqlQueryValue', attrs: { key: piece.key } }
                  : { type: 'text', text: piece.text }
              ),
          },
        ],
      }
    },
    caretExpectsValue() {
      const { state } = this.editor
      return expectsValue(
        state.doc.textBetween(0, state.selection.head, '\n', '0')
      )
    },
    /** Hides the explorer, until a value can go at the caret or a click. */
    hideExplorerWhileTyping() {
      this.typing = true
      this.explorerOffset = null
      this.setActiveRow(null)
      this.$refs.explorer?.hide()
    },
    /** The rows of data shown in the explorer, when it's open. */
    explorerRows() {
      const el = this.$refs.explorer?.getTeleportedElement()
      if (
        !this.isFocused ||
        !el ||
        el.classList.contains('visibility-hidden')
      ) {
        return []
      }
      return Array.from(
        el.querySelectorAll('.node-explorer-content__content')
      ).filter(
        (row) =>
          row.offsetParent !== null &&
          !row.parentElement.classList.contains(
            'node-explorer-content--level-0'
          )
      )
    },
    setActiveRow(row) {
      this.activeRow?.classList.remove('node-explorer-content__content--active')
      this.activeRow = row
      if (row) {
        row.classList.add('node-explorer-content__content--active')
        row.scrollIntoView({ block: 'nearest' })
      }
    },
    /**
     * The arrows go through the data of the open explorer, and Enter picks it:
     * the value is put in the query and the explorer closes.
     */
    handleExplorerKey(event) {
      if (!['ArrowDown', 'ArrowUp', 'Enter'].includes(event.key)) {
        return false
      }
      const rows = this.explorerRows()
      if (!rows.length) {
        return false
      }
      const index = rows.indexOf(this.activeRow)
      if (event.key === 'Enter') {
        if (index === -1) {
          return false
        }
        this.picked = false
        this.activeRow.click()
        if (this.picked) {
          this.hideExplorerWhileTyping()
        } else {
          // A group of data opens, and stays the active row.
          this.$nextTick(() => this.setActiveRow(this.activeRow))
        }
        return true
      }
      const step = event.key === 'ArrowDown' ? 1 : -1
      const next =
        index === -1
          ? step === 1
            ? 0
            : rows.length - 1
          : (index + step + rows.length) % rows.length
      this.setActiveRow(rows[next])
      return true
    },
    onSurfaceMouseDown() {
      this.mouseDown = true
      window.addEventListener('mouseup', this.onWindowMouseUp)
    },
    onWindowMouseUp() {
      window.removeEventListener('mouseup', this.onWindowMouseUp)
      // After the click, so the editor has the caret where it was clicked.
      setTimeout(() => {
        this.mouseDown = false
        // A click in the editor opens the explorer at the new caret.
        this.typing = false
        this.explorerOffset = null
        this.editor?.commands.repositionContext()
      })
    },
    /**
     * The position of the bottom of the caret, from the top left of the editor.
     */
    caretOffset() {
      const { view, state } = this.editor
      const coords = view.coordsAtPos(state.selection.head)
      const rect = this.$refs.surface.getBoundingClientRect()
      return { top: coords.bottom - rect.top, left: coords.left - rect.left }
    },
    getQuery() {
      const pieces = []
      this.editor.state.doc.descendants((node) => {
        if (node.type.name === 'postgresqlQueryValue') {
          pieces.push({ key: node.attrs.key })
        } else if (node.isText) {
          pieces.push({ text: node.text })
        }
      })
      return joinQuery(pieces)
    },
    /**
     * Emits the query, drops the parameter of each value that isn't in it
     * anymore, and brings back the parameter of a value an undo or a redo put
     * back in it.
     */
    emitQuery(parameters = this.parameters) {
      const query = this.getQuery()
      if (query !== this.query) {
        this.$emit('update:query', query)
      }
      const used = placeholderNames(query)
      const kept = []
      parameters.forEach((parameter) => {
        if (used.has(parameter.key)) {
          kept.push(parameter)
        } else {
          this.removedParameters[parameter.key] = parameter
        }
      })
      const keptKeys = new Set(kept.map(({ key }) => key))
      used.forEach((key) => {
        if (!keptKeys.has(key) && this.removedParameters[key]) {
          kept.push(this.removedParameters[key])
          delete this.removedParameters[key]
        }
      })
      if (
        kept.length !== this.parameters.length ||
        parameters !== this.parameters ||
        kept.some((parameter, index) => parameter !== this.parameters[index])
      ) {
        this.$emit('update:parameters', kept)
      }
      if (this.selectedKey && !used.has(this.selectedKey)) {
        this.selectedKey = null
      }
    },
    /**
     * Puts the data picked in the explorer in the query: in place of the
     * selected value, or as a new value at the cursor.
     *
     * @param {Object} data The `{ path, node }` picked in the explorer.
     */
    insertData({ path }) {
      this.picked = true
      const value = {
        formula: `get(${toFormulaStringLiteral(path)})`,
        mode: 'simple',
      }
      if (this.selectedKey) {
        this.$emit(
          'update:parameters',
          this.parameters.map((parameter) =>
            parameter.key === this.selectedKey
              ? { ...parameter, value }
              : parameter
          )
        )
        this.editor.commands.focus()
        return
      }

      // A removed value's key stays taken: a redo can bring it back.
      const key = nextValueKey([
        ...this.parameters.map((parameter) => parameter.key),
        ...Object.keys(this.removedParameters),
      ])
      this.editor
        .chain()
        .focus()
        .command(({ tr }) => {
          tr.replaceSelectionWith(
            this.editor.schema.nodes.postgresqlQueryValue.create({ key }),
            false
          )
          // The update is emitted below, with the new parameter.
          tr.setMeta('preventUpdate', true)
          return true
        })
        .run()
      this.emitQuery([...this.parameters, { key, value, id: uuid() }])
    },
    removeValue(key) {
      const { tr } = this.editor.state
      const positions = []
      tr.doc.descendants((node, pos) => {
        if (
          node.type.name === 'postgresqlQueryValue' &&
          node.attrs.key === key
        ) {
          positions.push(pos)
        }
      })
      positions.reverse().forEach((pos) => tr.delete(pos, pos + 1))
      this.editor.view.dispatch(tr)
    },
  },
}
</script>
