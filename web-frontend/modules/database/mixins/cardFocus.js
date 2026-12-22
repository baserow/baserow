/**
 * Keeps the keyboard focus on the row of a `RowCard` while a virtual buffer recycles
 * or reorders the card slots. The view renders its cards with `ref="cards"`, reads
 * `getFocusedCardRowId()` before changing the buffer and passes it to
 * `restoreCardFocus` afterwards.
 */
export default {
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
