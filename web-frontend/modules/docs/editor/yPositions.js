import { ySyncPluginKey } from '@tiptap/y-tiptap'
import * as Y from 'yjs'

// Yjs relative positions keep pointing at the same text while others edit
// before it. They're encoded as base64 to send and store them.
export function encodePosition(relativePosition) {
  const bytes = Y.encodeRelativePosition(relativePosition)
  return btoa(String.fromCharCode(...bytes))
}

export function decodePosition(encoded) {
  try {
    return Y.decodeRelativePosition(
      Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0))
    )
  } catch {
    return null
  }
}

// The collaboration state, when it can map between editor and Yjs positions.
export function getSyncState(state) {
  const ystate = ySyncPluginKey.getState(state)
  const binding = ystate?.binding
  if (
    !binding ||
    binding.invalidContentError !== null ||
    ystate.snapshot != null ||
    ystate.prevSnapshot != null ||
    binding.mapping.size === 0
  ) {
    return null
  }
  return ystate
}
