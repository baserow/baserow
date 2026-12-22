<template>
  <Button
    class="toast-button toast-button--bottom"
    :class="{
      'toast-button--pulsing': pulsing,
      'button--loading': loading,
    }"
    type="primary"
    button-type="button"
    :aria-disabled="loading"
    :aria-busy="loading"
    @focus="pause"
    @blur="scheduleClose"
    @mouseenter="pause"
    @mouseleave="scheduleClose"
    @keyup.esc.stop="close"
    @click="restore()"
  >
    <i class="button__icon iconoir-undo"></i>
    {{
      $t('restoreToast.restore', {
        type: itemType,
      })
    }}</Button
  >
</template>

<script>
import { announce } from '@baserow/modules/core/utils/announcement'
import Button from '@baserow/modules/core/components/Button'
import TrashService from '@baserow/modules/core/services/trash'
import { notifyIf } from '@baserow/modules/core/utils/error'

export default {
  name: 'RestoreToast',
  components: {
    Button,
  },
  props: {
    toast: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      loading: false,
      pulsing: true,
    }
  },
  computed: {
    itemType() {
      return this.$t('trashType.' + this.toast.data.trash_item_type)
    },
  },
  mounted() {
    announce(this.$t('restoreToast.deleted', { type: this.itemType }))
    if (this.toast.returnFocus && document.activeElement === document.body) {
      this.$el.focus()
    }
    this.pulseTimer = setTimeout(() => {
      this.pulsing = false
    }, 2000)
    this.scheduleClose()
  },
  beforeUnmount() {
    this.pause()
    clearTimeout(this.pulseTimer)
  },
  methods: {
    pause() {
      clearTimeout(this.closeTimer)
    },
    scheduleClose() {
      this.pause()
      if (!this.loading && !this.$el.matches(':focus, :hover')) {
        this.closeTimer = setTimeout(this.close, 5000)
      }
    },
    close() {
      if (document.activeElement === this.$el && this.toast.returnFocus) {
        const scope = this.$el.closest('.modal__box') ?? document
        scope.querySelector(this.toast.returnFocus)?.focus()
      }
      this.$store.dispatch('toast/remove', this.toast)
    },
    async restore() {
      if (this.loading) {
        return
      }
      this.pause()
      this.loading = true
      this.pulsing = false
      try {
        await TrashService(this.$client).restore(this.toast.data)
        announce(this.$t('restoreToast.restored', { type: this.itemType }))
      } catch (error) {
        notifyIf(error, 'trash')
      } finally {
        this.close()
        this.loading = false
      }
    },
  },
}
</script>
