import {
  computed,
  nextTick,
  onBeforeUnmount,
  proxyRefs,
  ref,
  unref,
  watch,
} from 'vue'
import _ from 'lodash'
import { useNuxtApp } from '#app'
import { FormContainerElementType } from '@baserow/modules/builder/elementTypes'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'

// A field can only read earlier form values, so defaults cannot depend on each other.
export function formContextAdditions(additions) {
  return { ...additions, dataScope: DATA_SCOPES.PRECEDING_FORM_DATA }
}

export function useFormElement({
  element,
  elementPage,
  elementType,
  applicationContext,
  isEditMode,
}) {
  const { $store } = useNuxtApp()
  const resolvedDefaultValue = computed(() =>
    elementType.value.getInitialFormDataValue(
      element.value,
      applicationContext.value
    )
  )
  const inputValue = ref(resolvedDefaultValue.value)
  const uniqueElementId = computed(() =>
    elementType.value.uniqueElementId({
      element: element.value,
      applicationContext: applicationContext.value,
    })
  )
  const formElementData = computed(() =>
    $store.getters['formData/getElementFormEntry'](
      unref(elementPage),
      uniqueElementId.value
    )
  )
  const formElementEdited = computed(() => formElementData.value.edited)
  const displayFormDataError = computed(
    () =>
      formElementData.value?.touched &&
      !formElementData.value.isValid &&
      !isEditMode.value
  )

  function setFormData(value) {
    const type = elementType.value
    const el = element.value
    const context = applicationContext.value
    return $store.dispatch('formData/setFormData', {
      page: unref(elementPage),
      uniqueElementId: uniqueElementId.value,
      payload: {
        value,
        elementId: el.id,
        touched: formElementData.value?.touched,
        type: type.formDataType(el, context),
        isValid: type.isValid(el, value, context),
      },
    })
  }

  function onFormElementTouch() {
    $store.dispatch('formData/setElementTouched', {
      page: unref(elementPage),
      wasTouched: true,
      uniqueElementId: uniqueElementId.value,
    })
  }

  function onFormElementEdit() {
    // Repetitions can have a public display mode inside the editor.
    if (isEditMode.value || applicationContext.value.mode === 'editing') {
      return false
    }
    $store.dispatch('formData/setElementEdited', {
      page: unref(elementPage),
      wasEdited: true,
      uniqueElementId: uniqueElementId.value,
    })
    return true
  }

  function handleFormElementChange(touch = onFormElementTouch) {
    if (
      !elementType.value.hasAncestorOfType(
        unref(elementPage),
        element.value,
        FormContainerElementType.getType()
      )
    ) {
      touch()
    }
  }

  watch(
    () => formElementData.value?.value,
    (value) => {
      inputValue.value = value
    }
  )
  // Reactive dependencies can yield a fresh array with the same contents.
  // Only follow a changed default until the visitor edits the field.
  watch(resolvedDefaultValue, (value, previousValue) => {
    if (!_.isEqual(value, previousValue) && !formElementEdited.value) {
      inputValue.value = value
    }
  })
  onBeforeUnmount(() => {
    $store.dispatch('formData/removeFormData', {
      page: unref(elementPage),
      uniqueElementId: uniqueElementId.value,
    })
  })

  return {
    inputValue,
    formElementData,
    formElementEdited,
    resolvedDefaultValue,
    displayFormDataError,
    formMethods: {
      setFormData,
      onFormElementTouch,
      handleFormElementChange,
      onFormElementEdit,
    },
  }
}

export async function changeSelection(form, value) {
  if (form.workflowActionsInProgress) {
    return
  }

  const changed = !_.isEqual(form.inputValue, value)
  form.inputValue = value
  form.handleFormElementChange()
  if (!changed || !form.onFormElementEdit()) {
    return
  }

  // Store the new value before workflow formulas read it.
  await nextTick()
  return form.fireEvent(form.elementType.getEventByName(form.element, 'change'))
}

export function useChangeableFormElement(element) {
  const { formMethods, ...state } = useFormElement(element)
  const form = { ...state, ...formMethods }
  watch(form.inputValue, form.setFormData, { immediate: true })
  const selection = proxyRefs({ ...element, ...form })
  return {
    ...form,
    onSelectionChange: (value) => changeSelection(selection, value),
  }
}
