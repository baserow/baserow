<template>
  <Context
    ref="context"
    class="postgresql-query-test-values"
    max-height-if-outside-viewport
    @shown="focusFirstEmpty"
    @keydown.enter.prevent="run"
    @keydown.esc.stop
    @keyup.esc.stop="hide"
  >
    <div class="postgresql-query-test-values__head">
      <div class="postgresql-query-test-values__title">
        {{ $t('postgresqlQueryTestValues.title') }}
      </div>
      <div class="postgresql-query-test-values__description">
        {{
          $t(
            'postgresqlQueryTestValues.description',
            { count: emptyCount },
            emptyCount
          )
        }}
      </div>
    </div>
    <div class="postgresql-query-test-values__rows">
      <div
        v-for="row in rows"
        :key="row.key"
        class="postgresql-query-test-values__row"
      >
        <span
          class="postgresql-query-value postgresql-query-test-values__chip"
          :class="{ 'postgresql-query-value--empty': !row.label }"
          :title="row.label"
        >
          <i class="postgresql-query-value__icon iconoir-sigma-function"></i>
          <span class="postgresql-query-value__label">{{
            row.label || $t('postgresqlQueryEditor.emptyValue')
          }}</span>
        </span>
        <div class="postgresql-query-test-values__field" :data-key="row.key">
          <FormInput
            v-model="inputs[row.key]"
            size="small"
            :error="Boolean(errors[row.key])"
            :placeholder="
              row.empty ? $t('postgresqlQueryTestValues.emptyPlaceholder') : ''
            "
            @update:model-value="errors[row.key] = ''"
          />
          <div
            v-if="errors[row.key]"
            class="postgresql-query-test-values__error"
          >
            {{ errors[row.key] }}
          </div>
          <div
            v-else-if="!row.empty && row.hint && inputs[row.key] === row.text"
            class="postgresql-query-test-values__hint"
          >
            {{ row.hint }}
          </div>
        </div>
      </div>
    </div>
    <div class="postgresql-query-test-values__footer">
      <ButtonText type="secondary" size="small" @click="$emit('run-empty')">
        {{ $t('postgresqlQueryTestValues.runEmpty') }}
      </ButtonText>
      <Button
        size="small"
        icon="iconoir-play"
        :loading="loading"
        :disabled="loading"
        @click="run"
      >
        {{ $t('postgresqlQueryTestValues.run') }}
      </Button>
    </div>
  </Context>
</template>

<script>
/**
 * Asks for the values of a test of a PostgreSQL query, when some of its values
 * have nothing in the editor, like a page parameter of a page that isn't
 * visited. The values typed are used for that test only.
 */
export default {
  name: 'PostgreSQLQueryTestValues',
  props: {
    /**
     * The values of the query, in its order: `{ key, label, text, empty, hint,
     * json }`, where `text` is what the value is in the editor, `empty` whether
     * that's nothing, and `json` `list` or `object` for a value typed in as
     * JSON.
     */
    rows: {
      type: Array,
      required: true,
    },
    /**
     * The values typed in before, by key, shown in place of the editor's.
     */
    typed: {
      type: Object,
      required: false,
      default: () => ({}),
    },
    loading: {
      type: Boolean,
      required: false,
      default: false,
    },
  },
  emits: ['run', 'run-empty'],
  data() {
    return { inputs: {}, errors: {} }
  },
  computed: {
    emptyCount() {
      return this.rows.filter(({ empty }) => empty).length
    },
  },
  methods: {
    show(target) {
      this.inputs = Object.fromEntries(
        this.rows.map(({ key, text }) => [key, this.typed[key] ?? text])
      )
      this.errors = {}
      this.$refs.context.show(target, 'bottom', 'right', 8)
    },
    hide() {
      this.$refs.context.hide()
    },
    focusFirstEmpty() {
      this.$nextTick(() => {
        const first = this.rows.find(({ key }) => !this.inputs[key])
        const el = this.$refs.context.$refs.contextEl
        // The first empty value, else the first one selected, so that Enter
        // runs the test again.
        const input = el.querySelector(
          first ? `[data-key="${first.key}"] input` : 'input'
        )
        input?.focus()
        if (!first) {
          input?.select()
        }
      })
    },
    run() {
      this.errors = Object.fromEntries(
        this.rows
          .map(({ key, json }) => [key, this.jsonError(json, this.inputs[key])])
          .filter(([, error]) => error)
      )
      if (Object.keys(this.errors).length) {
        return
      }
      this.$emit('run', { ...this.inputs })
    },
    /**
     * @param {string|null} kind `list` or `object` when the value is one.
     * @param {string} input What's typed in.
     * @returns {string} Why it isn't JSON of that kind, or nothing.
     */
    jsonError(kind, input) {
      if (!kind || !input) {
        return ''
      }
      let value
      try {
        value = JSON.parse(input)
      } catch {
        value = undefined
      }
      const isList = Array.isArray(value)
      const isObject = value !== null && typeof value === 'object' && !isList
      if (kind === 'list' ? isList : isObject) {
        return ''
      }
      return kind === 'list'
        ? this.$t('postgresqlQueryTestValues.invalidList')
        : this.$t('postgresqlQueryTestValues.invalidObject')
    },
  },
}
</script>
