// A popup can be teleported or opened by a sibling. Only the most recently
// opened popup handles keys, regardless of DOM order.
const stack = []

export function listenForPopupKeys(target, handlers) {
  function handleKey(event) {
    if (
      stack.at(-1) !== handleKey ||
      event.defaultPrevented ||
      event.isComposing ||
      (event.key === 'Escape' && event.repeat)
    ) {
      return
    }

    handlers[event.type](event)
  }

  stack.push(handleKey)
  target.addEventListener('keydown', handleKey)
  if (handlers.keyup) {
    target.addEventListener('keyup', handleKey)
  }

  return () => {
    const index = stack.indexOf(handleKey)
    if (index !== -1) {
      stack.splice(index, 1)
    }
    target.removeEventListener('keydown', handleKey)
    target.removeEventListener('keyup', handleKey)
  }
}
