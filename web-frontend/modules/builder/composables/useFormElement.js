import { computed, onBeforeUnmount, ref, unref, watch } from 'vue'
import _ from 'lodash'
import { useNuxtApp } from '#app'
import { FormContainerElementType } from '@baserow/modules/builder/elementTypes'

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
    $store.dispatch('formData/setElementEdited', {
      page: unref(elementPage),
      wasEdited: true,
      uniqueElementId: uniqueElementId.value,
    })
  }

  function handleFormElementChange() {
    if (
      !elementType.value.hasAncestorOfType(
        unref(elementPage),
        element.value,
        FormContainerElementType.getType()
      )
    ) {
      onFormElementTouch()
    }
  }

  watch(
    () => formElementData.value?.value,
    (value) => {
      inputValue.value = value
    }
  )
  watch(resolvedDefaultValue, (value, previousValue) => {
    if (!_.isEqual(value, previousValue) && !formElementData.value.edited) {
      inputValue.value = value
    }
  })
  watch(inputValue, setFormData, { immediate: true })
  onBeforeUnmount(() => {
    $store.dispatch('formData/removeFormData', {
      page: unref(elementPage),
      uniqueElementId: uniqueElementId.value,
    })
  })

  return {
    inputValue,
    resolvedDefaultValue,
    displayFormDataError,
    setFormData,
    onFormElementTouch,
    handleFormElementChange,
    onFormElementEdit,
  }
}
