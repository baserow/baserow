<template>
  <div class="data-source-test-form">
    <Button
      v-if="showButton"
      :loading="tester.isLoading"
      :disabled="tester.isLoading"
      class="data-source-test-form__button"
      type="secondary"
      @click="tester.test()"
    >
      {{ buttonLabel }}
    </Button>

    <section class="data-source-test-form__result">
      <div class="data-source-test-form__result-header">
        <div class="data-source-test-form__result-title">
          {{ $t('dataSourceTestForm.lastResponse') }}
          <Badge v-if="tester.error" color="red" size="small" rounded indicator>
            {{ $t('dataSourceTestForm.failed') }}
          </Badge>
          <Badge
            v-else-if="tester.hasSampleData"
            color="green"
            size="small"
            rounded
            indicator
          >
            {{ $t('dataSourceTestForm.succeeded') }}
          </Badge>
        </div>
        <div class="data-source-test-form__result-actions">
          <SegmentControl
            v-if="!tester.error && table"
            v-model:active-index="viewIndex"
            class="data-source-test-form__view"
            :segments="views"
            size="small"
          />
          <ButtonText
            v-if="tester.error || tester.hasSampleData"
            icon="iconoir-expand"
            size="small"
            @click="$refs.sampleDataModal.show()"
          >
            {{ $t('dataSourceTestForm.openInFull') }}
          </ButtonText>
        </div>
      </div>
      <pre
        v-if="tester.error"
        class="data-source-test-form__code data-source-test-form__code--error"
        >{{ tester.error }}</pre
      >
      <div
        v-else-if="table && viewIndex === TABLE_VIEW"
        class="data-source-test-form__table"
      >
        <div class="data-source-test-form__table-scroll">
          <table v-if="table.rows">
            <thead>
              <tr>
                <th
                  v-for="column in table.columns"
                  :key="column"
                  :class="{
                    'data-source-test-form__cell--number':
                      table.numbers.has(column),
                  }"
                >
                  {{ column }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, index) in table.rows" :key="index">
                <td
                  v-for="column in table.columns"
                  :key="column"
                  :class="cellClasses(row[column], column)"
                >
                  {{ formatCell(row[column]) }}
                </td>
              </tr>
            </tbody>
          </table>
          <table v-else class="data-source-test-form__fields">
            <tbody>
              <tr v-for="column in table.columns" :key="column">
                <th scope="row">{{ column }}</th>
                <td
                  :class="{
                    'data-source-test-form__cell--null':
                      table.row[column] === null ||
                      table.row[column] === undefined,
                  }"
                >
                  {{ formatCell(table.row[column]) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-if="table.rows" class="data-source-test-form__table-footer">
          <span>
            {{
              $t(
                'dataSourceTestForm.rowCount',
                { count: table.total },
                table.total
              )
            }}
          </span>
          <span>
            {{
              $t(
                'dataSourceTestForm.columnCount',
                { count: table.columns.length },
                table.columns.length
              )
            }}
          </span>
        </div>
      </div>
      <pre
        v-else-if="shown.hasSampleData"
        class="data-source-test-form__code"
        >{{ formattedSampleData }}</pre
      >
      <p v-else class="data-source-test-form__empty">
        {{ $t('dataSourceTestForm.testDescription') }}
      </p>
    </section>

    <SampleDataModal
      ref="sampleDataModal"
      :sample-data="tester.error || tester.sampleData"
      :title="sampleDataModalTitle"
      :subtitle="$t('dataSourceTestForm.sampleDataModalSubTitle')"
    />
  </div>
</template>

<script setup>
import { computed, inject, ref, watchEffect } from 'vue'
import SampleDataModal from '@baserow/modules/core/components/SampleDataModal'
import SegmentControl from '@baserow/modules/core/components/SegmentControl'
import { useDataSourceTest } from '@baserow/modules/builder/composables/useDataSourceTest'

// A long answer is cut short here, the modal shows all of it.
const MAX_FORMATTED_LENGTH = 10000
// The table shows this many rows at most, the modal shows all of them.
const MAX_TABLE_ROWS = 50
const TABLE_VIEW = 0

const { $i18n } = useNuxtApp()

const applicationContext = inject('applicationContext')

const props = defineProps({
  dataSource: {
    type: Object,
    required: true,
  },
  page: {
    type: Object,
    required: true,
  },
  /**
   * Called before the test, to save what the form changed: the test
   * dispatches the saved data source. Resolves to false when the test must
   * not run, like when the form isn't valid.
   */
  beforeTest: {
    type: Function,
    required: false,
    default: null,
  },
  /**
   * Whether to show a Test button. A service form which has a Test button of
   * its own shares the test through `dataSourceTest` and hides this one.
   */
  showButton: {
    type: Boolean,
    required: false,
    default: true,
  },
})

// Shared with the service form when the data source form provides it.
const tester =
  inject('dataSourceTest', null) ??
  useDataSourceTest({
    dataSource: () => props.dataSource,
    page: () => props.page,
    applicationContext: () => applicationContext,
    beforeTest: () => props.beforeTest?.(),
  })

/**
 * The sample data shown, kept as it was while a test runs. The test first saves
 * the form, so a data source switching between one row and a list briefly has
 * the sample data of the other shape, which would flash as something else.
 */
const shown = ref({ hasSampleData: false, sampleData: null })
watchEffect(() => {
  if (!tester.isLoading) {
    shown.value = {
      hasSampleData: tester.hasSampleData,
      sampleData: tester.sampleData,
    }
  }
})

const formattedSampleData = computed(() => {
  const formatted = JSON.stringify(shown.value.sampleData, null, 2) ?? ''
  return formatted.length > MAX_FORMATTED_LENGTH
    ? `${formatted.slice(0, MAX_FORMATTED_LENGTH)}…`
    : formatted
})

const views = computed(() => [
  { label: $i18n.t('dataSourceTestForm.table') },
  { label: $i18n.t('dataSourceTestForm.json') },
])
// Rows are easier to read as a table, so it's shown first.
const viewIndex = ref(TABLE_VIEW)

const isPlainObject = (value) =>
  value !== null && typeof value === 'object' && !Array.isArray(value)

/**
 * The sample data as a table, when it's rows: a list of objects, shown as rows
 * and columns, or one object, shown as its fields and their values. Anything
 * else, like text, is only shown as JSON.
 */
const table = computed(() => {
  const data = shown.value.hasSampleData ? shown.value.sampleData : null
  const all = Array.isArray(data) ? data : [data]
  if (!all.length || !all.every(isPlainObject)) {
    return null
  }
  const columns = [...new Set(all.flatMap((row) => Object.keys(row)))]
  if (!columns.length) {
    return null
  }
  const numbers = new Set(
    columns.filter((column) =>
      all.every((row) => row[column] == null || typeof row[column] === 'number')
    )
  )
  return Array.isArray(data)
    ? {
        columns,
        numbers,
        rows: data.slice(0, MAX_TABLE_ROWS),
        total: data.length,
      }
    : { columns, numbers, row: data }
})

function formatCell(value) {
  if (value === null || value === undefined) {
    return 'null'
  }
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}

function cellClasses(value, column) {
  return {
    'data-source-test-form__cell--null': value === null || value === undefined,
    'data-source-test-form__cell--number': table.value.numbers.has(column),
  }
}

const sampleDataModalTitle = computed(() =>
  $i18n.t('dataSourceTestForm.sampleDataModalTitle', {
    dataSourceName: props.dataSource.name,
  })
)

const buttonLabel = computed(() =>
  tester.hasSampleData
    ? $i18n.t('dataSourceTestForm.buttonLabelTestAgain')
    : $i18n.t('dataSourceTestForm.buttonLabelTest')
)
</script>
