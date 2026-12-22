import { getModalTeleportedElement } from '@baserow/modules/core/utils/dom'
import { listenForPopupKeys } from '@baserow/modules/core/utils/popupKeyboard'

// Keep scrolling locked until the last modal closes.
const openModals = new Map()

export default {
  provide() {
    return {
      registerChild: this.registerChild,
      unregisterChild: this.unregisterChild,
    }
  },
  inject: {
    parentRegisterModal: {
      from: 'registerChild',
      default: null,
    },
    parentUnregisterModal: {
      from: 'unregisterChild',
      default: null,
    },
  },
  emits: ['hidden', 'show'],
  data() {
    return {
      open: false,
      // Firefox and Chrome both can both have a different `target` element on `click`
      // when you release the mouse at different coordinates. Therefore we expect this
      // variable to be set on mousedown to be consistent.
      downElement: null,
      isModal: true,
      children: [],
    }
  },
  props: {
    canClose: {
      type: Boolean,
      default: true,
      required: false,
    },
  },
  mounted() {
    this.$bus.$on('close-modals', this.hide)
    if (this.parentRegisterModal) {
      this.parentRegisterModal(this)
    }
  },
  beforeUnmount() {
    this.$bus.$off('close-modals', this.hide)
    this.removeModalListeners()
    if (this.parentUnregisterModal) {
      this.parentUnregisterModal(this)
    }
  },
  methods: {
    /**
     * Toggle the open state of the modal.
     */
    toggle(value) {
      if (value === undefined) {
        value = !this.open
      }

      if (value) {
        this.show()
      } else {
        this.hide()
      }
    },
    /**
     * Returns if the modal is open or not.
     */
    isOpen() {
      return this.open
    },
    /**
     * Show the modal.
     */
    show() {
      if (openModals.has(this)) {
        return
      }

      this.open = true
      const stopListening = listenForPopupKeys(window, {
        keydown: this.onModalKeydown,
        keyup: this.onModalKeyup,
      })
      openModals.set(this, stopListening)
      document.body.classList.add('prevent-scroll')
      document.body.addEventListener('mousedown', this.onBodyMousedown)
      this.$emit('show')
    },
    onModalKeydown(event) {
      if (event.key === 'Escape' && this.canClose) {
        event.preventDefault()
        this.hide()
      }
    },
    onBodyMousedown(event) {
      this.downElement = event.target
    },
    /**
     * Hide the modal.
     */
    hide(emit = true) {
      if (!openModals.has(this)) {
        return
      }

      // A child context or modal may be teleported outside the parent.
      if (this.children.some((child) => child.open === true)) {
        return
      }

      // Leave the DOM in place until the parent context's outside click
      // handler has checked whether the click was inside this modal.
      setTimeout(() => {
        if (!openModals.has(this)) {
          this.open = false
        }
      })

      this.removeModalListeners()
      if (emit) {
        this.$emit('hidden')
      }
    },
    removeModalListeners() {
      const stopListening = openModals.get(this)
      if (!stopListening) {
        return
      }
      stopListening()
      openModals.delete(this)
      document.body.removeEventListener('mousedown', this.onBodyMousedown)
      if (openModals.size === 0) {
        document.body.classList.remove('prevent-scroll')
      }
    },
    registerChild(child) {
      this.children.push(child)
    },
    unregisterChild(child) {
      const index = this.children.indexOf(child)
      if (index !== -1) {
        this.children.splice(index, 1)
      }
    },
    /**
     * If someone actually clicked on the modal wrapper and not one of his children the
     * modal should be closed.
     */
    outside() {
      if (this.downElement === this.$refs.modalEl && this.canClose) {
        this.hide()
      }
    },
    getTeleportedElement() {
      return getModalTeleportedElement(this.$refs)
    },
  },
}
