<template>
  <Button
    class="toast-button"
    :class="{ 'button--loading': loading }"
    type="primary"
    button-type="button"
    :aria-disabled="loading"
    :aria-busy="loading"
    @focusin="pauseClose"
    @focusout="scheduleClose"
    @mouseenter="pauseClose"
    @mouseleave="scheduleClose"
    @keydown.esc.stop.prevent
    @keyup.esc.stop="!loading && close()"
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
import autoCloseToast from '@baserow/modules/core/mixins/autoCloseToast'
import Button from '@baserow/modules/core/components/Button'
import TrashService from '@baserow/modules/core/services/trash'
import { notifyIf } from '@baserow/modules/core/utils/error'

export default {
  name: 'RestoreToast',
  components: {
    Button,
  },
  mixins: [autoCloseToast],
  props: {
    toast: {
      type: Object,
      required: true,
    },
  },
  data() {
    return {
      loading: false,
    }
  },
  computed: {
    itemType() {
      return this.$t('trashType.' + this.toast.data.trash_item_type)
    },
  },
  mounted() {
    this.$announcer.announce(
      this.$t('restoreToast.deleted', { type: this.itemType })
    )
    if (
      this.toast.returnFocus?.focusOnMount &&
      document.activeElement === document.body
    ) {
      this.$el.focus()
    }
  },
  methods: {
    close() {
      if (document.activeElement === this.$el && this.toast.returnFocus) {
        const scope = this.$el.closest('.modal__box') ?? document
        scope.querySelector(this.toast.returnFocus.target)?.focus()
      }
      this.$store.dispatch('toast/remove', this.toast)
    },
    async restore() {
      if (this.loading) {
        return
      }
      this.pauseClose()
      this.loading = true
      try {
        await TrashService(this.$client).restore(this.toast.data)
        this.$announcer.announce(
          this.$t('restoreToast.restored', { type: this.itemType })
        )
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
