<template>
  <form @submit.prevent>
    <FormGroup
      v-if="!hasParentIntegration"
      :label="$t('smtpEmailForm.integrationDropdownLabel')"
      small-label
      required
      class="margin-bottom-2"
    >
      <IntegrationDropdown
        v-if="application"
        v-model="values.integration_id"
        :application="application"
        :integrations="integrations"
        :integration-type="integrationType"
        :allow-editing="
          allowIntegrationEditing || application.type === 'database'
        "
      />
    </FormGroup>
    <template
      v-if="
        selectedIntegration &&
        (!selectedIntegration.connected ||
          integrationType.getMissingScopes(selectedIntegration, service)
            .length > 0)
      "
    >
      <p class="margin-bottom-2">{{ $t('googleSheets.consentRequired') }}</p>
      <OAuthAccountForm
        :default-values="selectedIntegration"
        :integration-type="integrationType"
        :application="application"
        :service-types="[serviceType.getType()]"
      />
    </template>
    <p class="margin-bottom-2">{{ $t('googleSheets.help') }}</p>
    <FormGroup
      v-for="field in serviceType.formulaFields"
      :key="field"
      :label="$t(`googleSheets.${field}`)"
      small-label
      required
      class="margin-bottom-2"
      :class="{
        'integration-formula-picker':
          field === worksheetField && canPickWorksheet,
      }"
    >
      <InjectedFormulaInput
        v-if="field === worksheetField"
        v-model="values[field]"
        allow-raw-values
        :raw-value-to-formula="worksheetFormula"
        :placeholder="$t(`googleSheets.${field}`)"
      >
        <template
          v-if="canPickWorksheet"
          #raw-input="{ value, input, disabled, readOnly }"
        >
          <Dropdown
            :model-value="value"
            :disabled="disabled || readOnly"
            :loading="loadingWorksheets"
            :placeholder="$t('googleSheets.loadWorksheets')"
            show-search
            :before-show="loadWorksheets"
            @update:model-value="input"
          >
            <DropdownItem
              v-for="sheet in worksheetItems"
              :key="sheet.value"
              :value="sheet.value"
              :name="sheet.title"
            />
          </Dropdown>
        </template>
        <template
          v-if="canPickWorksheet"
          #mode-toggle="{ mode, toggle, disabled }"
        >
          <ButtonText
            class="integration-formula-picker__toggle"
            size="small"
            button-type="button"
            :disabled="disabled"
            @click="toggleWorksheet(toggle)"
          >
            {{
              mode === 'raw'
                ? $t('googleSheets.useFormula')
                : $t('googleSheets.pickFromList')
            }}
          </ButtonText>
        </template>
      </InjectedFormulaInput>
      <InjectedFormulaInput
        v-else
        v-model="values[field]"
        :allow-raw-values="field === 'spreadsheet'"
        :placeholder="$t(`googleSheets.${field}`)"
      />
      <p v-if="field === worksheetField && worksheetError">
        {{ worksheetError }}
      </p>
    </FormGroup>
    <FormGroup
      v-for="(options, field) in serviceType.optionFields"
      :key="field"
      :label="$t(`googleSheets.${field}`)"
      small-label
      class="margin-bottom-2"
    >
      <Dropdown v-model="values[field]">
        <DropdownItem
          v-for="option in options"
          :key="option"
          :value="option"
          :name="$t(`googleSheets.${option}`)"
        />
      </Dropdown>
    </FormGroup>
    <Checkbox v-if="serviceType.hasHeaders" v-model="values.headers">{{
      $t('googleSheets.headers')
    }}</Checkbox>
  </form>
</template>
<script setup>
import { computed, inject, reactive, ref, watch, unref } from 'vue'
import { toFormulaStringLiteral } from '@baserow/modules/core/formula'
import { useForm } from '@baserow/modules/core/composables/useForm'
import IntegrationDropdown from '@baserow/modules/core/components/integrations/IntegrationDropdown'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import OAuthAccountForm from '@baserow/modules/integrations/oauthAccount/components/OAuthAccountForm'
const props = defineProps({
  defaultValues: { type: Object, default: () => ({}) },
  application: { type: Object, default: null },
  service: { type: Object, default: null },
  serviceType: { type: Object, default: null },
  allowIntegrationEditing: Boolean,
})
const emit = defineEmits(['values-changed'])
const { $store, $registry, $client, $i18n } = useNuxtApp()
const serviceType = computed(
  () => props.serviceType || $registry.get('service', props.service?.type)
)
// Builder data sources own the account selection in their parent form.
const dataSourceIntegrationId = inject('dataSourceIntegrationId', undefined)
const hasParentIntegration = dataSourceIntegrationId !== undefined
const values = reactive({
  ...(hasParentIntegration ? {} : { integration_id: null }),
  ...Object.fromEntries(
    serviceType.value.formulaFields.map((field) => [field, {}])
  ),
  ...Object.fromEntries(
    Object.entries(serviceType.value.optionFields).map(([field, options]) => [
      field,
      options[0],
    ])
  ),
  ...(serviceType.value.hasHeaders ? { headers: false } : {}),
})
const worksheetField = serviceType.value.formulaFields.find(
  (field) => field === 'worksheet' || field === 'worksheet_id'
)
// New services arrive with empty simple formulas. Keep saved expressions intact.
const defaults = computed(() => {
  const result = { ...props.defaultValues }
  for (const field of ['spreadsheet', worksheetField]) {
    if (!field || !(field in values)) continue
    const value = result[field]
    if (!value?.formula && value?.mode !== 'advanced') {
      result[field] = { ...value, formula: '', mode: 'raw' }
    }
  }
  return result
})
const form = useForm({
  defaultValues: defaults,
  values,
  allowedValues: Object.keys(values),
  emit,
})
const getFormValues = form.getFormValues
defineExpose({ ...form, getFormValues })
const integrationType = $registry.get('integration', 'google')
const integrations = computed(() =>
  props.application
    ? $store.getters['integration/getIntegrations'](props.application).filter(
        ({ type }) => type === 'google'
      )
    : []
)
const selectedIntegration = computed(() =>
  integrations.value.find(
    ({ id }) =>
      id ===
      (hasParentIntegration
        ? unref(dataSourceIntegrationId)
        : values.integration_id)
  )
)
const worksheets = ref([])
const loadingWorksheets = ref(false)
const worksheetError = ref('')
const spreadsheetLiteral = computed(() => {
  const value = values.spreadsheet
  if (value?.mode === 'raw') return value.formula
  if (value?.mode && value.mode !== 'simple') return null
  const match = /^\s*'((?:[^'\\]|\\.)*)'\s*$/.exec(value?.formula || '')
  return match ? match[1].replace(/\\(.)/g, '$1') : null
})
const canPickWorksheet = computed(() =>
  Boolean(
    worksheetField &&
    spreadsheetLiteral.value &&
    selectedIntegration.value?.connected &&
    !integrationType.getMissingScopes(selectedIntegration.value, props.service)
      .length
  )
)
const worksheet = computed(() => values[worksheetField])
// Use Google's gid fragment to distinguish picked IDs from raw titles like "0".
function worksheetValue(id) {
  return worksheetField === 'worksheet_id' ? String(id) : `#gid=${id}`
}
function worksheetFormula(value) {
  if (worksheetField === 'worksheet_id' && /^\d+$/.test(value)) return value
  return /^#gid=(\d+)$/.exec(value)?.[1] ?? toFormulaStringLiteral(value)
}
function toggleWorksheet(toggle) {
  const { mode, formula } = worksheet.value
  if (mode !== 'raw' && /^\d+$/.test(formula)) {
    values[worksheetField] = {
      ...worksheet.value,
      mode: 'raw',
      formula: worksheetValue(formula),
    }
  } else {
    toggle()
  }
}
const worksheetItems = computed(() => {
  const items = worksheets.value.map(({ sheetId, title }) => ({
    value: worksheetValue(sheetId),
    title,
  }))
  const current = worksheet.value?.formula
  if (current && !items.some(({ value }) => value === current)) {
    items.unshift({ value: current, title: current })
  }
  return items
})
let controller
// Only resolve a saved selection immediately. Avoid querying each keystroke
// while the spreadsheet ID is being edited.
watch(
  [
    spreadsheetLiteral,
    selectedIntegration,
    canPickWorksheet,
    () => worksheet.value?.mode,
  ],
  ([spreadsheet], previous, onCleanup) => {
    onCleanup(() => controller?.abort())
    worksheets.value = []
    worksheetError.value = ''
    loadingWorksheets.value = false
    if (
      (!previous.length || previous[0] === spreadsheet) &&
      canPickWorksheet.value &&
      worksheet.value.mode === 'raw' &&
      worksheet.value.formula
    ) {
      loadWorksheets()
    }
  },
  { immediate: true }
)

/** Discard stale responses when the account, spreadsheet or input mode changes. */
async function loadWorksheets() {
  if (loadingWorksheets.value || worksheets.value.length) return
  controller = new AbortController()
  const { signal } = controller
  loadingWorksheets.value = true
  worksheetError.value = ''
  try {
    const { data } = await $client.get(
      `/integrations/oauth/google/${selectedIntegration.value.id}/worksheets/`,
      { params: { spreadsheet: spreadsheetLiteral.value }, signal }
    )
    if (!signal.aborted) worksheets.value = data
  } catch (error) {
    if (signal.aborted) return
    error.handler?.handled()
    worksheetError.value = $i18n.t(
      error.response?.data?.error === 'ERROR_GOOGLE_SHEETS_API_DISABLED'
        ? 'googleSheets.apiDisabled'
        : 'googleSheets.worksheetsError'
    )
  } finally {
    if (!signal.aborted) loadingWorksheets.value = false
  }
}
</script>
