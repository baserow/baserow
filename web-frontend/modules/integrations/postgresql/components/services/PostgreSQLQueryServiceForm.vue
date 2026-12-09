<template>
  <form class="postgresql-query-form" @submit.prevent>
    <FormGroup
      class="postgresql-query-form__query"
      :helper-text="$t('postgresqlQueryServiceForm.databaseUser')"
      small-label
      required
    >
      <template #label>
        <span class="postgresql-query-form__query-label">{{
          $t('postgresqlQueryServiceForm.query')
        }}</span>
      </template>
      <template v-if="labelComponents.length" #after-label>
        <component
          :is="component"
          v-for="(component, index) in labelComponents"
          :key="index"
        />
      </template>
      <button
        v-if="foldHint"
        type="button"
        class="postgresql-query-form__folded"
        :aria-label="$t('postgresqlQueryServiceForm.showQuery')"
        @click="foldHint = ''"
      >
        <span class="postgresql-query-form__folded-query">
          {{ firstQueryLine || $t('postgresqlQueryServiceForm.noQuery') }}
        </span>
        <span v-if="queryLineCount" class="postgresql-query-form__folded-count">
          {{ $t('postgresqlQueryServiceForm.lines', queryLineCount) }}
        </span>
        <span class="postgresql-query-form__folded-hint">{{ foldHint }}</span>
        <i
          class="iconoir-nav-arrow-down postgresql-query-form__folded-icon"
        ></i>
      </button>
      <PostgreSQLQueryEditor
        v-show="!foldHint"
        ref="queryEditor"
        v-model:query="values.query"
        v-model:parameters="values.parameters"
        :label="$t('postgresqlQueryServiceForm.query')"
        :placeholder="$t('postgresqlQueryServiceForm.queryPlaceholder')"
      >
        <template #footer>
          <div
            v-if="queryError"
            class="postgresql-query-form__error"
            role="alert"
          >
            <i class="iconoir-warning-triangle" />
            <span>{{ queryError }}</span>
          </div>
          <div
            v-else-if="rowIdWarning"
            class="postgresql-query-form__warning"
            role="status"
          >
            <i class="iconoir-info-circle" />
            <span>{{ rowIdWarning }}</span>
          </div>
          <div class="postgresql-query-form__bar">
            <span class="postgresql-query-form__returns">
              {{ $t('postgresqlQueryServiceForm.returns') }}
            </span>
            <SegmentControl
              class="postgresql-query-form__shape"
              size="small"
              :segments="shapes"
              :active-index="values.returns_list ? 1 : 0"
              @update:active-index="values.returns_list = $event === 1"
            />
            <div class="postgresql-query-form__bar-actions">
              <button
                v-tooltip:[helpTooltipOptions]="
                  $t('postgresqlQueryServiceForm.queryHelper')
                "
                type="button"
                class="postgresql-query-form__info"
                :aria-label="$t('postgresqlQueryServiceForm.queryHelper')"
              >
                <i class="iconoir-info-circle" />
              </button>
              <ButtonText
                type="secondary"
                size="small"
                icon="iconoir-align-left"
                :disabled="!values.query.trim()"
                @click="formatQuery"
              >
                {{ $t('postgresqlQueryServiceForm.format') }}
              </ButtonText>
              <Button
                v-if="dataSourceTest"
                ref="testButton"
                size="small"
                icon="iconoir-play"
                :loading="dataSourceTest.isLoading"
                :disabled="dataSourceTest.isLoading"
                @click="test"
              >
                {{ $t('postgresqlQueryServiceForm.test') }}
              </Button>
              <PostgreSQLQueryTestValues
                v-if="dataSourceTest"
                ref="testValues"
                :rows="testRows"
                :typed="typedTestValues"
                :loading="dataSourceTest.isLoading"
                @run="runWithTestValues"
                @run-empty="runWithEmptyValues"
              />
            </div>
          </div>
        </template>
      </PostgreSQLQueryEditor>
    </FormGroup>
  </form>
</template>

<script>
import form from '@baserow/modules/core/mixins/form'
import PostgreSQLQueryEditor from '@baserow/modules/integrations/postgresql/components/services/PostgreSQLQueryEditor'
import PostgreSQLQueryTestValues from '@baserow/modules/integrations/postgresql/components/services/PostgreSQLQueryTestValues'
import { postgresqlParameterRowsRules } from '@baserow/modules/integrations/core/validators'
import { useVuelidate } from '@vuelidate/core'
import { POSTGRESQL_QUERY_TYPE } from '@baserow/modules/integrations/core/enums'
import {
  splitQuery,
  valuesInText,
} from '@baserow/modules/integrations/postgresql/postgresqlQuery'
import {
  getFormulaLabel,
  getFormulaPaths,
} from '@baserow/modules/integrations/core/formulaText'
import RuntimeFormulaContext from '@baserow/modules/core/runtimeFormulaContext'
import { resolveFormula } from '@baserow/modules/core/formula'
import { computed } from 'vue'
import { uuid } from '@baserow/modules/core/utils/string'

/**
 * @param {*} value A value of the query, as the editor resolves it.
 * @returns {boolean} Whether it's nothing: what binds as NULL or matches nothing.
 */
const isEmptyValue = (value) =>
  value === null ||
  value === undefined ||
  value === '' ||
  (Array.isArray(value) && value.length === 0)

/**
 * @param {*} value A value of the query, as the editor resolves it.
 * @returns {string} The value as its test input shows it.
 */
const valueText = (value) => {
  if (isEmptyValue(value)) {
    return ''
  }
  if (typeof value === 'object') {
    return JSON.stringify(value)
  }
  return String(value)
}

/**
 * @param {*} value A value of the query, as the editor resolves it.
 * @returns {string|null} `list` or `object` for a value typed in as JSON.
 */
const jsonKind = (value) => {
  if (Array.isArray(value)) {
    return 'list'
  }
  return value !== null && typeof value === 'object' ? 'object' : null
}

/**
 * @param {string} query A query.
 * @returns {boolean} Whether it orders its rows, outside of its strings.
 */
const hasOrderBy = (query) =>
  /\border\s+by\b/i.test(query.replace(/'(?:[^']|'')*'/g, "''"))

/**
 * @param {string} formula A formula.
 * @returns {Object} The formula as a value of the query: in simple mode when it
 *   only reads one piece of data, like the editor's own values.
 */
const toFormulaValue = (formula) => ({
  formula,
  mode: /^get\('[^']*'\)$/.test(formula.trim()) ? 'simple' : 'advanced',
})

/**
 * Formats a query, with each clause on its own line and the keywords in upper
 * case. The formatter is only loaded when it's used.
 *
 * @param {string} query The query.
 * @returns {Promise<string>} The formatted query.
 */
export const formatSQL = async (query) => {
  const { format } = await import('sql-formatter')
  return format(query, {
    language: 'postgresql',
    paramTypes: { named: [':'] },
    keywordCase: 'upper',
    tabWidth: 2,
  })
}

/**
 * The form of the PostgreSQL query data source: a query that only reads, the
 * values of its `:name` parameters, and whether it returns its first row or a
 * list of its rows. The data source form above it has the integration.
 */
export default {
  name: 'PostgreSQLQueryServiceForm',
  components: { PostgreSQLQueryEditor, PostgreSQLQueryTestValues },
  mixins: [form],
  inject: {
    // Provided by the data source form, to test from the query.
    dataSourceTest: { default: null },
    // What the values can read, provided by the application, e.g. by the
    // data source form of the builder.
    formulaData: { default: null },
  },
  provide() {
    return {
      // Lets a component beside the label, like Kuma's, read the query and
      // put a new one in its place.
      postgresqlQueryForm: {
        query: computed(() => this.values.query),
        apply: (generated) => this.applyGenerated(generated),
        undo: () => this.undoGenerated(),
        // Folds the editor to one line, e.g. while Kuma's card is open, with
        // the hint shown beside it. An empty hint unfolds it.
        fold: (hint) => (this.foldHint = hint || ''),
      },
    }
  },
  props: {
    service: {
      type: Object,
      required: false,
      default: null,
    },
  },
  setup() {
    return { v$: useVuelidate() }
  },
  data() {
    return {
      allowedValues: ['returns_list', 'query', 'parameters'],
      values: {
        returns_list: false,
        query: '',
        parameters: [],
      },
      formatError: '',
      // When set, the editor is folded to one line, with this hint.
      foldHint: '',
      // The values typed in to test the query, by key, for as long as the form
      // is open. Only the ones that differ from the editor's are kept, a
      // cleared one included.
      typedTestValues: {},
      // The values of the query when it was last tested.
      testRows: [],
      // The help wraps, as a few lines.
      helpTooltipOptions: { contentClasses: ['tooltip__content--expandable'] },
      // The query, values and shape before a generated query was applied.
      beforeGenerated: null,
    }
  },
  computed: {
    queryLines() {
      return this.values.query.trim()
        ? this.values.query.trim().split('\n')
        : []
    },
    firstQueryLine() {
      return this.queryLines[0] || ''
    },
    queryLineCount() {
      return this.queryLines.length
    },
    labelComponents() {
      return Object.values(this.$registry.getAll('plugin')).flatMap((plugin) =>
        plugin.getPostgreSQLQueryFormComponents()
      )
    },
    shapes() {
      return [
        { label: this.$t('postgresqlQueryServiceForm.oneRow') },
        { label: this.$t('postgresqlQueryServiceForm.listOfRows') },
      ]
    },
    /**
     * Why the columns of the saved query couldn't be found, like a table that
     * doesn't exist, or why it couldn't be formatted.
     */
    queryError() {
      if (this.formatError) {
        return this.formatError
      }
      const keys = this.values.parameters.map(({ key }) => key)
      if (valuesInText(this.values.query, keys).size) {
        return this.$t('postgresqlQueryServiceForm.valueInText')
      }
      // The service is the saved one, which isn't a PostgreSQL query yet while
      // another type of data source is being switched to it.
      if (this.service?.type !== POSTGRESQL_QUERY_TYPE) {
        return ''
      }
      return this.service.columns_error || ''
    },
    /**
     * A list of rows without an `id` column is identified by position, which
     * a button on a row then uses to find it again.
     */
    rowIdWarning() {
      // The schema of the saved query, which has its columns once found.
      const properties = this.service?.schema?.items?.properties
      if (
        this.service?.type !== POSTGRESQL_QUERY_TYPE ||
        !this.values.returns_list ||
        !properties ||
        'id' in properties
      ) {
        return ''
      }
      return hasOrderBy(this.values.query)
        ? this.$t('postgresqlQueryServiceForm.noIdColumnOrdered')
        : this.$t('postgresqlQueryServiceForm.noIdColumn')
    },
  },
  watch: {
    'values.query'() {
      this.formatError = ''
    },
  },
  methods: {
    /**
     * Where a value of the editor comes from, by the first piece of data its
     * formula reads.
     */
    testValueHint(formula) {
      const [path] = getFormulaPaths({ $registry: this.$registry }, formula)
      if (!path) {
        return ''
      }
      return (
        this.formulaData?.getValueSource(path) ||
        this.$t('postgresqlQueryTestValues.fromEditor')
      )
    },
    /**
     * The value of a formula as the editor resolves it, null when it can't be.
     */
    resolveValue(formula) {
      const context =
        this.formulaData?.getFormulaContext() ||
        new RuntimeFormulaContext({}, null)
      try {
        return resolveFormula(
          formula,
          {
            get: (name) => this.$registry.get('runtimeFormulaFunction', name),
          },
          new Proxy(context, { get: (target, prop) => target.get(prop) })
        )
      } catch {
        return null
      }
    },
    /**
     * The values of the query, in its order, with what each is in the editor.
     */
    getTestRows() {
      const formulas = Object.fromEntries(
        this.values.parameters.map(({ key, value }) => [key, value])
      )
      const keys = splitQuery(this.values.query, Object.keys(formulas))
        .map(({ key }) => key)
        .filter(Boolean)
      return [...new Set(keys)].map((key) => {
        const formula = formulas[key]
        const value = formula?.formula ? this.resolveValue(formula) : null
        return {
          key,
          label: getFormulaLabel(
            { $registry: this.$registry },
            formula,
            this.formulaData?.getPathLabel
          ),
          text: valueText(value),
          empty: isEmptyValue(value),
          json: jsonKind(value),
          hint: this.testValueHint(formula),
        }
      })
    },
    /**
     * The values typed in before, for the values the query has now.
     */
    currentTypedTestValues() {
      const rows = Object.fromEntries(
        this.testRows.map((row) => [row.key, row])
      )
      return Object.fromEntries(
        Object.entries(this.typedTestValues)
          .filter(([key]) => rows[key])
          .map(([key, input]) => [
            key,
            // A list or an object is typed in as its JSON, which the popover
            // checked.
            rows[key].json && input !== '' ? JSON.parse(input) : input,
          ])
      )
    },
    /**
     * Tests the query. When it has values, the values for the test are asked
     * first, with what each is in the editor or was typed in before.
     */
    async test() {
      this.testRows = this.getTestRows()
      if (this.testRows.length) {
        // The popover reads the rows it's given when it opens.
        await this.$nextTick()
        this.$refs.testValues.show(this.$refs.testButton.$el)
        return
      }
      this.dataSourceTest.test()
    },
    runWithTestValues(inputs) {
      for (const { key, text } of this.testRows) {
        // A cleared value is tested as empty, not as the editor's.
        const input = inputs[key] ?? ''
        if (input !== text) {
          this.typedTestValues[key] = input
        } else {
          delete this.typedTestValues[key]
        }
      }
      this.$refs.testValues.hide()
      this.dataSourceTest.test({ testValues: this.currentTypedTestValues() })
    },
    runWithEmptyValues() {
      this.$refs.testValues.hide()
      this.dataSourceTest.test()
    },
    /**
     * Puts a generated query in place of the current one, with its values and
     * shape. The form saves it like any other change, and `undoGenerated` puts
     * the previous query back.
     *
     * @param {Object} generated The `query`, its `parameters` as
     *   `{ name, formula }` and whether it `returns_list`.
     */
    applyGenerated({ query, parameters, returns_list: returnsList }) {
      this.beforeGenerated = JSON.parse(
        JSON.stringify({
          query: this.values.query,
          parameters: this.values.parameters,
          returns_list: this.values.returns_list,
        })
      )
      this.values.parameters = parameters.map(({ name, formula }) => ({
        key: name,
        value: toFormulaValue(formula),
        id: uuid(),
      }))
      this.values.query = query
      this.values.returns_list = returnsList
    },
    /**
     * Puts back the query a generated one replaced, see `applyGenerated`.
     */
    undoGenerated() {
      if (!this.beforeGenerated) {
        return
      }
      const {
        query,
        parameters,
        returns_list: returnsList,
      } = this.beforeGenerated
      this.beforeGenerated = null
      this.values.parameters = parameters
      this.values.query = query
      this.values.returns_list = returnsList
    },
    async formatQuery() {
      try {
        this.values.query = await formatSQL(this.values.query)
      } catch {
        this.formatError = this.$t('postgresqlQueryServiceForm.formatFailed')
      }
    },
  },
  validations() {
    return {
      values: {
        parameters: postgresqlParameterRowsRules((...args) => this.$t(...args)),
      },
    }
  },
}
</script>
