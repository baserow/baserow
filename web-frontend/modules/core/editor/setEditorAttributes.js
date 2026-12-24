import _ from 'lodash'

// TipTap supplies this default when creating the view. Later setOptions calls
// replace the view's attributes with editorProps.attributes.
export function getEditorAttributes(attributes) {
  return { role: 'textbox', ...attributes }
}

// Apply the field metadata to the editable surface while preserving the
// editor's clipboard, keyboard and other event handlers.
export function setEditorAttributes(editor, fieldAttributes) {
  if (!editor || editor.isDestroyed) return
  const { editorProps } = editor.options
  const attributes = getEditorAttributes(fieldAttributes)
  if (!_.isEqual(editorProps.attributes, attributes)) {
    editor.setOptions({ editorProps: { ...editorProps, attributes } })
  }
}
