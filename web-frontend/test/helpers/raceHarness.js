import { flushPromises } from '@vue/test-utils'

/**
 * Returns every order of the given items.
 *
 * @param {Array} items
 * @returns {Array<Array>}
 */
export const permutations = (items) =>
  items.length <= 1
    ? [items]
    : items.flatMap((item, index) =>
        permutations([...items.slice(0, index), ...items.slice(index + 1)]).map(
          (rest) => [item, ...rest]
        )
      )

/**
 * The cases of a `test.each` running a race once per order its events can happen
 * in, as `[label, order]`, e.g. `['row 1 data > row 2 data', [...]]`.
 *
 * @param {Array<String>} names The events of the race.
 * @returns {Array<[String, Array<String>]>}
 */
export const everyOrder = (names) =>
  permutations(names).map((order) => [order.join(' > '), order])

/**
 * Creates a race between overlapping flows, e.g. two openings of a modal, whose
 * events the test makes happen in a chosen order:
 *
 * - `hold(name, value)` returns a promise, typically a mock server reply, that
 *   resolves with `value` only once the event `name` is released. Several holds can
 *   share a name: they are released together, and later ones resolve right away.
 * - `step(name, callback)` declares an event the test triggers itself, e.g.
 *   advancing the timers so a debounced call runs. It's always ready.
 * - `releaseInOrder(order)` releases the events by priority: at each step, the
 *   first event of `order` that is ready, i.e. held by a pending promise or a
 *   step, happens. An event may only become ready once another one happened, e.g.
 *   a data request that starts once the page is loaded, so every order of the
 *   names is a valid interleaving. An event that never becomes ready, e.g. the
 *   request of a cancelled flow, is skipped.
 *
 * The test then asserts that the final state is the one the last started flow
 * produces, whatever the order.
 *
 * @returns {{
 *   hold: (name: String, value?: any) => Promise,
 *   step: (name: String, callback: Function) => void,
 *   releaseInOrder: (order: Array<String>) => Promise<Array<String>>,
 * }}
 */
export const createRace = () => {
  // Maps an event name to the resolvers of the promises it holds.
  const held = new Map()
  const steps = new Map()
  // A hold of an event that already happened resolves right away.
  const released = new Set()

  const hold = (name, value) =>
    new Promise((resolve) => {
      if (released.has(name)) {
        resolve(value)
      } else {
        held.set(name, [...(held.get(name) || []), () => resolve(value)])
      }
    })

  const step = (name, callback) => {
    steps.set(name, callback)
  }

  const isReady = (name) => steps.has(name) || held.has(name)

  /**
   * Releases the events as described above, and returns the names of those that
   * happened, in the order they did.
   */
  const releaseInOrder = async (order) => {
    const remaining = [...order]
    const happened = []
    await flushPromises()
    while (remaining.length) {
      const next = remaining.find(isReady)
      if (next === undefined) {
        break
      }
      remaining.splice(remaining.indexOf(next), 1)
      happened.push(next)
      released.add(next)
      if (steps.has(next)) {
        const callback = steps.get(next)
        steps.delete(next)
        await callback()
      } else {
        const resolvers = held.get(next)
        held.delete(next)
        resolvers.forEach((resolve) => resolve())
      }
      await flushPromises()
    }
    return happened
  }

  return { hold, step, releaseInOrder }
}
