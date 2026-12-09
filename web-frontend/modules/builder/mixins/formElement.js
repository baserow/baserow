import { computed, reactive, toRef } from 'vue'
import element from '@baserow/modules/builder/mixins/element'
import {
  formContextAdditions,
  useFormElement,
} from '@baserow/modules/builder/composables/useFormElement'

export default {
  mixins: [element],
  data() {
    // Options API initializes data before computed properties. Build the form
    // from props and injections so immediate input watchers see its default.
    const formContext = computed(() => ({
      ...this.injectedApplicationContext,
      ...formContextAdditions(this.applicationContextAdditions),
    }))
    return reactive({
      formContext,
      ...useFormElement({
        element: toRef(this.$props, 'element'),
        elementPage: computed(() => this.elementPage),
        elementType: computed(() =>
          this.$registry.get('element', this.element.type)
        ),
        applicationContext: formContext,
        isEditMode: computed(() => this.mode === 'editing'),
      }),
    })
  },
  computed: {
    applicationContext() {
      return this.formContext
    },
    errorMessage() {
      return this.displayFormDataError ? this.getErrorMessage() : ''
    },
  },
  methods: {
    /** Override this method to display the right error message. */
    getErrorMessage() {
      return ''
    },
  },
}
