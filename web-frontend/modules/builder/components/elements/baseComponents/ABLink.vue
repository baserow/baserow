<template>
  <component
    :is="url !== null ? 'a' : 'div'"
    :class="[
      {
        'ab-link': variant !== 'button',
        'ab-button ab-button--medium': variant === 'button',
        'ab-button--full-width': variant === 'button' && fullWidth === true,
      },
      forceActiveClass,
    ]"
    v-bind="{ ...linkAttributes, ...$attrs }"
    @click="handleClick"
    @keydown.enter.space="handleKeydown"
  >
    <slot></slot>
  </component>
</template>

<script>
/**
 * @typedef ABLink
 */

export default {
  name: 'ABLink',
  inject: {
    mode: { from: 'mode' },
    builderPageModal: { from: 'builderPageModal', default: null },
  },
  inheritAttrs: false,
  props: {
    /**
     * @type {string} - The variant of the link. Can be `link` (default) or `button`.
     */
    variant: {
      type: String,
      required: false,
      default: 'link',
      validator(value) {
        return ['link', 'button'].includes(value)
      },
    },
    /**
     * @type {Boolean} - Wheter the button should be full width.
     */
    fullWidth: {
      type: Boolean,
      required: false,
      default: false,
    },
    /**
     * @type {string} - The target of the link. Can be `self` (default), `blank`
     * or `modal`. `modal` renders a button displaying the internal page the URL
     * leads to in a modal, or navigating to it where there is no modal.
     */
    target: {
      type: String,
      required: false,
      default: 'self',
      validator(value) {
        return ['self', 'blank', 'modal'].includes(value)
      },
    },
    /**
     * @type {string} - The URL of the link.
     */
    url: {
      type: String,
      required: false,
      default: null,
    },
    /**
     * @type {Boolean} - Whether the active class should be applied to the link.
     */
    forceActive: {
      type: Boolean,
      required: false,
      default: false,
    },
  },
  computed: {
    /**
     * Opening a page of the application in a modal doesn't navigate: it looks
     * like the other links but acts as a button. Without an address, a click
     * before the page is interactive has nothing to follow.
     */
    opensModal() {
      return this.target === 'modal' && Boolean(this.url?.startsWith('/'))
    },
    linkAttributes() {
      if (this.url === null) {
        return {}
      }
      if (this.opensModal) {
        return { role: 'button', tabindex: 0, 'aria-haspopup': 'dialog' }
      }
      return {
        href: this.url,
        target: this.target === 'blank' ? '_blank' : '_self',
        rel: this.isExternalLink ? 'noopener noreferrer' : null,
      }
    },
    isExternalLink() {
      if (this.url === null) {
        return false
      }
      return !this.url.startsWith('/')
    },
    forceActiveClass() {
      return this.forceActive ? `ab-${this.variant}--force-active` : ''
    },
  },
  methods: {
    /**
     * A link acting as a button is activated with the keyboard like a button.
     */
    handleKeydown(event) {
      if (this.opensModal) {
        event.preventDefault()
        this.handleClick(event)
      }
    },
    handleClick(event) {
      if (this.url === null) {
        return
      }

      if (this.mode === 'editing' || !this.url) {
        event.preventDefault()
        return
      }
      if (this.opensModal) {
        event.preventDefault()
        if (this.builderPageModal) {
          this.builderPageModal.open(this.url)
        } else if (this.$route.path !== this.url) {
          this.$router.push(this.url)
        }
        return
      }
      if (this.target !== 'blank' && this.url.startsWith('/')) {
        event.preventDefault()
        if (this.$route.path !== this.url) {
          this.$router.push(this.url)
        }
      }
    },
  },
}
</script>
