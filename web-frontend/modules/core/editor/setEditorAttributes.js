import _ from 'lodash'

// Apply the field metadata to the editable surface while preserving the
// editor's clipboard, keyboard and other event handlers.
export function setEditorAttributes(editor, attributes) {
  if (!editor || editor.isDestroyed) return
  const { editorProps } = editor.options
  if (!_.isEqual(editorProps.attributes, attributes)) {
    editor.setOptions({ editorProps: { ...editorProps, attributes } })
  }
}
