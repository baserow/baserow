/**
 * Keeps the keyboard focus on the row of a `RowCard` while a virtual buffer recycles
 * or reorders the card slots. The view renders its cards with `ref="cards"`, reads
 * `getFocusedCardRowId()` before changing the buffer and passes it to
 * `restoreCardFocus` afterwards.
 */
export default {
  beforeUnmount() {
    this.neighbourCardWait?.abort()
  },
  methods: {
    findCard(rowId) {
      return this.$refs.cards?.find((card) => card.row.id === rowId)
    },
    getFocusedCardRowId() {
      return this.$refs.cards?.find((card) =>
        card.$el.contains(document.activeElement)
      )?.row.id
    },
    /**
     * Waits until the rows that a Tab needs are loaded. Resolves to `false` when the
     * user did something else in the meantime, so the focus must stay where it is.
     * More Tabs in the same direction are ignored until then.
     */
    async waitForNeighbourCard(rowsLoaded, { row, event: { shiftKey } }) {
      const wait = new AbortController()
      this.neighbourCardWait = wait
      const onInput = (event) => {
        if (event.key === 'Tab' && event.shiftKey === shiftKey) {
          event.preventDefault()
          event.stopPropagation()
        } else if (
          !['Shift', 'Control', 'Alt', 'Meta', 'CapsLock'].includes(
            event.key
          ) &&
          !(event.type === 'focusin' && this.getFocusedCardRowId() === row.id)
        ) {
          wait.abort()
        }
      }
      for (const type of [
        'pointerdown',
        'click',
        'wheel',
        'keydown',
        'focusin',
      ]) {
        window.addEventListener(type, onInput, {
          capture: true,
          signal: wait.signal,
        })
      }
      await rowsLoaded
      const undisturbed = !wait.signal.aborted
      wait.abort()
      return undisturbed
    },
    /**
     * After the next render, focuses the card of the row when it is still rendered
     * but nothing has the focus anymore, or blurs a card whose slot now shows another
     * row.
     */
    restoreCardFocus(rowId) {
      if (rowId === undefined) {
        return
      }
      this.$nextTick(() => {
        const active = document.activeElement
        const card = this.findCard(rowId)
        if (card && active === document.body) {
          card.focus()
        } else if (!card && this.getFocusedCardRowId() !== undefined) {
          active.blur()
        }
      })
    },
  },
}
