<template>
  <Teleport to="body">
    <div
      v-if="open"
      class="ab-modal"
      :class="deviceType ? `ab-modal--${deviceType}` : null"
      role="dialog"
      aria-modal="true"
      @mousedown.self="overlayPressed = true"
      @click.self="onOverlayClick"
    >
      <div class="ab-modal__box">
        <button
          type="button"
          class="ab-modal__close"
          :title="$t('action.close')"
          @click="close"
        >
          <i class="iconoir-xmark"></i>
        </button>
        <div class="ab-modal__content">
          <slot></slot>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
/**
 * A modal for the application builder, styled with the theme of the application.
 * It's controlled with the `open` prop and asks to be closed by emitting `close`
 * when the visitor clicks the close button, clicks outside it or presses Escape.
 */
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useStore } from 'vuex'

defineOptions({ name: 'ABModal' })

const props = defineProps({
  /**
   * @type {Boolean} - Whether the modal is displayed.
   */
  open: {
    type: Boolean,
    required: false,
    default: false,
  },
})

const emit = defineEmits(['close'])
const store = useStore()
// The device type modifier lets the styles adapt the modal to each device.
const deviceType = computed(() => store.getters['page/getDeviceTypeSelected'])

// Only a click both pressed and released on the overlay closes the modal, so
// selecting text in the modal and releasing the mouse outside keeps it open.
const overlayPressed = ref(false)

const close = () => {
  emit('close')
}

const onOverlayClick = () => {
  if (overlayPressed.value) {
    close()
  }
  overlayPressed.value = false
}

// Escape is handled on keydown, like the dropdowns inside the modal, so an Escape
// already consumed by one of them (default prevented) doesn't close the modal.
const onKeydown = (event) => {
  if (event.key === 'Escape' && !event.defaultPrevented) {
    close()
  }
}

const setListening = (open) => {
  if (typeof window === 'undefined') {
    return
  }
  if (open) {
    window.addEventListener('keydown', onKeydown)
    document.body.classList.add('prevent-scroll')
  } else {
    window.removeEventListener('keydown', onKeydown)
    document.body.classList.remove('prevent-scroll')
  }
}

watch(() => props.open, setListening, { immediate: true })

onBeforeUnmount(() => setListening(false))
</script>
