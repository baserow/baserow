<template>
  <div class="http-key-value-list">
    <template v-if="rows.length || lockedRow">
      <div class="http-key-value-list__header">
        <label class="control__label control__label--small">
          {{ $t('coreHTTPRequestServiceForm.name') }}
        </label>
        <label class="control__label control__label--small">
          {{ $t('coreHTTPRequestServiceForm.value') }}
        </label>
      </div>
      <div
        v-if="lockedRow"
        class="http-key-value-list__row http-key-value-list__locked-row"
      >
        <div class="http-key-value-list__name">
          <FormInput
            :model-value="lockedRow.name"
            :aria-label="$t('httpKeyValueList.lockedName')"
            disabled
          />
        </div>
        <div class="http-key-value-list__value">
          <div
            v-tooltip="lockedValue"
            class="form-input form-input--disabled formula-input-field formula-input-field--disabled http-key-value-list__locked-value"
          >
            <span
              v-if="lockedRow.prefix"
              class="http-key-value-list__locked-prefix"
              >{{ lockedRow.prefix }}</span
            >
            <span class="get-formula-component">
              <span class="get-formula-component__content">
                <span class="get-formula-component__source">
                  <i
                    class="get-formula-component__source-icon iconoir-key-alt"
                  ></i>
                  <span class="get-formula-component__source-name">{{
                    lockedRow.source
                  }}</span>
                </span>
                <span class="get-formula-component__leaf">{{
                  lockedRow.label
                }}</span>
              </span>
            </span>
          </div>
        </div>
        <div
          class="http-key-value-list__action http-key-value-list__locked-icon"
        >
          <i
            v-tooltip="$t('httpKeyValueList.lockedRowTooltip')"
            class="iconoir-lock"
          ></i>
        </div>
      </div>
      <div
        v-for="(row, index) in rows"
        :key="row.id"
        class="http-key-value-list__row"
      >
        <div class="http-key-value-list__name">
          <FormInput
            :model-value="row.key"
            :aria-label="
              $t(`httpKeyValueList.${keyPrefix}Name`, { number: index + 1 })
            "
            :error-description-id="`${errorId}-${index}`"
            :error="!!errorAt(index)"
            :placeholder="$t('coreHTTPRequestServiceForm.namePlaceholder')"
            @update:model-value="updateRow(index, { key: $event })"
            @blur="v$.$touch()"
          />
        </div>
        <div class="http-key-value-list__value">
          <InjectedFormulaInput
            :model-value="row.value"
            :aria-label="
              $t(`httpKeyValueList.${keyPrefix}Value`, { number: index + 1 })
            "
            :placeholder="$t('coreHTTPRequestServiceForm.valuePlaceholder')"
            @update:model-value="updateRow(index, { value: $event })"
          />
        </div>
        <div class="http-key-value-list__action">
          <ButtonIcon
            :aria-label="$t('action.delete')"
            icon="iconoir-bin"
            @click="deleteRow(row)"
          />
        </div>
        <div
          v-show="errorAt(index)"
          :id="`${errorId}-${index}`"
          class="error http-key-value-list__error"
        >
          {{ errorAt(index) }}
        </div>
      </div>
    </template>
    <ButtonText
      type="secondary"
      size="small"
      icon="iconoir-plus"
      @click="createRow"
    >
      {{ addLabel }}
    </ButtonText>
  </div>
</template>

<script setup>
/**
 * The editable list of key/value pairs of an HTTP request, like its headers or
 * query params, where each value is a formula.
 */
import { computed } from 'vue'
import { useVuelidate } from '@vuelidate/core'
import InjectedFormulaInput from '@baserow/modules/core/components/formula/InjectedFormulaInput'
import { uuid } from '@baserow/modules/core/utils/string'
import { httpKeyValueRowsRules } from '@baserow/modules/integrations/core/validators'

const { $i18n } = useNuxtApp()

const props = defineProps({
  /**
   * The prefix of the key a new row gets, followed by its position.
   */
  keyPrefix: {
    type: String,
    required: true,
  },
  addLabel: {
    type: String,
    required: true,
  },
  /**
   * A row added by the server, like the key of an HTTP authentication: shown
   * locked, without its value. `name` is the header or query parameter,
   * `prefix` the text before the key, `source` the integration's name and
   * `label` what the key stands for.
   */
  lockedRow: {
    type: Object,
    required: false,
    default: null,
  },
})

const rows = defineModel({ type: Array, default: () => [] })

// What the server sends in the locked row, the key itself left out.
const lockedValue = computed(() => {
  if (!props.lockedRow) {
    return ''
  }
  const { prefix, source, label } = props.lockedRow
  return `${prefix ? `${prefix} ` : ''}${source} › ${label}`
})

const rules = {
  rows: httpKeyValueRowsRules((...args) => $i18n.t(...args)),
}

const v$ = useVuelidate(rules, { rows: computed(() => rows.value) })

const errorId = `${useId()}-error`
const errorAt = (index) => v$.value.rows.$each.$message[index]?.[0]

const updateRow = (index, changes) => {
  rows.value = rows.value.map((row, rowIndex) =>
    rowIndex === index ? { ...row, ...changes } : row
  )
}

const createRow = () => {
  rows.value = [
    ...rows.value,
    {
      key: `${props.keyPrefix}${rows.value.length + 1}`,
      value: { formula: '', mode: 'simple' },
      id: uuid(),
    },
  ]
}

const deleteRow = ({ id }) => {
  rows.value = rows.value.filter((row) => row.id !== id)
}
</script>
