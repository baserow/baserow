import { getModalTeleportedElement } from '@baserow/modules/core/utils/dom'

// Modals can be siblings in the component tree even when one covers another.
const openModals = new Set()

function onKeydown(event) {
  // A dropdown can consume this keydown before it reaches the window.
  if (event.key !== 'Escape' || event.defaultPrevented || event.repeat) {
    return
  }
  const modal = [...openModals].at(-1)
  if (modal?.canClose) {
    modal.hide()
  }
}

export default {
  mixins: [],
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
      this.open = true
      openModals.add(this)
      window.addEventListener('keydown', onKeydown)
      // File and video previews navigate on arrow key release.
      if (this.onModalKeyup) {
        window.addEventListener('keyup', this.onModalKeyup)
      }
      document.body.classList.add('prevent-scroll')
      document.body.addEventListener('mousedown', this.onBodyMousedown)
      this.$emit('show')
    },
    onBodyMousedown(event) {
      this.downElement = event.target
    },
    /**
     * Hide the modal.
     */
    hide(emit = true) {
      if (!this.open) {
        return
      }

      // A child context or modal may be teleported outside the parent.
      if (this.children.some((child) => child.open === true)) {
        return
      }

      // This is a temporary fix. What happens is the modal is opened by a context menu
      // item and the user closes the modal, the element is first deleted and then the
      // click outside event of the context is fired. It then checks if the click was
      // inside one of his children, but because the modal element doesn't exists
      // anymore it thinks it was outside, so is closes the context menu which we don't
      // want automatically.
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
      if (!openModals.delete(this)) {
        return
      }
      document.body.removeEventListener('mousedown', this.onBodyMousedown)
      if (this.onModalKeyup) {
        window.removeEventListener('keyup', this.onModalKeyup)
      }
      if (openModals.size === 0) {
        document.body.classList.remove('prevent-scroll')
        window.removeEventListener('keydown', onKeydown)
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
