import _ from 'lodash'
import { mapActions } from 'vuex'
import element from '@baserow/modules/builder/mixins/element'
import { FormContainerElementType } from '@baserow/modules/builder/elementTypes'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'

let formDataOwnerCount = 0

export default {
  mixins: [element],
  data() {
    return {
      inputValue: null,
      formDataOwner: ++formDataOwnerCount,
    }
  },
  computed: {
    /**
     * A form element's own formulas read only the form elements placed before
     * it, so two defaults can't read each other. The other flags of this scope
     * equal the page-level scope.
     */
    applicationContext() {
      return {
        ...this.injectedApplicationContext,
        ...this.applicationContextAdditions,
        dataScope: DATA_SCOPES.PRECEDING_FORM_DATA,
      }
    },
    resolvedDefaultValue() {
      const init = this.elementType.getInitialFormDataValue(
        this.element,
        this.applicationContext
      )
      return init
    },
    uniqueElementId() {
      return this.elementType.uniqueElementId({
        element: this.element,
        applicationContext: this.applicationContext,
      })
    },
    formElementData() {
      return this.$store.getters['formData/getElementFormEntry'](
        this.elementPage,
        this.uniqueElementId
      )
    },
    elementFormDataValue() {
      return this.formElementData?.value
    },
    formElementInvalid() {
      return this.$store.getters['formData/getElementInvalid'](
        this.elementPage,
        this.uniqueElementId
      )
    },
    displayFormDataError() {
      return (
        this.formElementTouched && this.formElementInvalid && !this.isEditMode
      )
    },
    errorMessage() {
      return this.displayFormDataError ? this.getErrorMessage() : ''
    },
    formElementTouched() {
      return this.$store.getters['formData/getElementTouched'](
        this.elementPage,
        this.uniqueElementId
      )
    },
    /**
     * Whether the visitor changed the value of this form element. From then
     * on it keeps its value instead of following its default value, until its
     * form container resets it.
     */
    formElementEdited() {
      return this.$store.getters['formData/getElementEdited'](
        this.elementPage,
        this.uniqueElementId
      )
    },
    /**
     * Returns whether the form element is a descendant of a form container.
     * @returns {Boolean} If one or more ancestors is a form container.
     */
    isDescendantOfFormContainer() {
      return this.$store.getters['element/getAncestors'](
        this.elementPage,
        this.element
      ).some(({ type }) => type === FormContainerElementType.getType())
    },
  },
  beforeUnmount() {
    this.unsetFormData()
  },
  methods: {
    ...mapActions({
      actionSetFormData: 'formData/setFormData',
      actionRemoveFormData: 'formData/removeFormData',
    }),
    /*
     * When a form element has been modified (e.g. a user has inputted a value),
     * mark it as touched if it's not inside a form container. Call this from
     * user input events, not value watchers: defaults and resets aren't user edits.
     */
    handleFormElementChange() {
      if (!this.isDescendantOfFormContainer) {
        this.onFormElementTouch()
      }
    },
    setFormData(value) {
      return this.actionSetFormData({
        page: this.elementPage,
        uniqueElementId: this.uniqueElementId,
        payload: {
          value,
          elementId: this.element.id,
          owner: Math.max(this.formElementData.owner ?? 0, this.formDataOwner),
          touched: this.formElementTouched,
          type: this.elementType.formDataType(
            this.element,
            this.applicationContext
          ),
          isValid: this.elementType.isValid(
            this.element,
            value,
            this.applicationContext
          ),
        },
      })
    },
    unsetFormData() {
      // A newer copy of this element, mounted before this one unmounts, owns it.
      if (this.formElementData.owner !== this.formDataOwner) {
        return
      }
      return this.actionRemoveFormData({
        page: this.elementPage,
        uniqueElementId: this.uniqueElementId,
      })
    },
    /**
     * Responsible for marking this form element as being 'touched' by a
     * user. This will help influence whether to display validation errors.
     */
    onFormElementTouch() {
      this.$store.dispatch('formData/setElementTouched', {
        page: this.elementPage,
        wasTouched: true,
        uniqueElementId: this.uniqueElementId,
      })
    },
    /**
     * Responsible for marking this form element as being 'edited' by a
     * visitor, so that it stops following its default value. Call this from
     * user input events that change the value, not from value watchers. In
     * the editor it does nothing: the element keeps showing the default value
     * that is being configured.
     */
    onFormElementEdit() {
      if (this.isEditMode || this.applicationContext.mode === 'editing') {
        return
      }
      this.$store.dispatch('formData/setElementEdited', {
        page: this.elementPage,
        wasEdited: true,
        uniqueElementId: this.uniqueElementId,
      })
    },
    /** Override this method to display the right error message */
    getErrorMessage() {
      return ''
    },
  },
  watch: {
    /**
     * When a form element's formData value changes.
     */
    elementFormDataValue: {
      handler(newValue) {
        this.inputValue = newValue
      },
    },
    /**
     * The default value is computed again each time data its formulas could
     * read changes, and an array or an object is then a new one with the same
     * content. The field only goes back to its default value when that value
     * really changed, otherwise it would lose what the visitor entered. Once
     * the visitor edited the field, it keeps its value and stops following
     * its default value.
     */
    resolvedDefaultValue: {
      handler(newValue, oldValue) {
        if (!_.isEqual(newValue, oldValue) && !this.formElementEdited) {
          this.inputValue = newValue
        }
      },
      immediate: true,
    },
    inputValue: {
      handler(newValue) {
        this.setFormData(newValue)
      },
      immediate: true,
    },
  },
}
