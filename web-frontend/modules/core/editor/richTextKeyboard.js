export function handleEditorKeydown(view, event) {
  if (event.key !== 'Escape' || !view.editable) {
    return false
  }

  if (view.composing || event.isComposing || event.repeat) {
    event.stopPropagation()
    return true
  }

  // ProseMirror's fallback cancels every Escape. Let plugins update their
  // state once and prevent the event themselves when they dismiss a popup.
  view.someProp('handleKeyDown', (handle) => handle(view, event))
  return true
}

// A menu can be teleported to the body. Only listen within that menu and
// its editor so a selection left in another field cannot take Escape.
export function listenForEditorMenuEscape(editor, menu, dismiss) {
  const input = editor.view.dom
  function onKeydown(event) {
    if (
      event.key !== 'Escape' ||
      event.defaultPrevented ||
      event.repeat ||
      event.isComposing ||
      editor.view.composing
    ) {
      return
    }
    event.preventDefault()
    event.stopPropagation()
    dismiss()
    editor.view.focus()
  }

  input.addEventListener('keydown', onKeydown)
  menu.addEventListener('keydown', onKeydown)
  return () => {
    input.removeEventListener('keydown', onKeydown)
    menu.removeEventListener('keydown', onKeydown)
  }
}
