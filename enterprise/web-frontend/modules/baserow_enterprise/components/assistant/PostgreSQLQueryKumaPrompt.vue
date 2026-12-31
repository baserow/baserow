<template>
  <KumaInlinePrompt
    ref="kumaPrompt"
    :enabled="Boolean(target?.id)"
    :link-label="$t('postgresqlQueryKumaPrompt.link')"
    :title="$t('postgresqlQueryKumaPrompt.title')"
    :placeholder="$t('postgresqlQueryKumaPrompt.placeholder')"
    :submit-label="$t('postgresqlQueryKumaPrompt.submit')"
    :working-label="$t('postgresqlQueryKumaPrompt.working')"
    :prompt-label="$t('postgresqlQueryKumaPrompt.requestLabel')"
    :prompt-hidden="!consented"
    :blocked-message="tablesError"
    :ready="Boolean(table) && consented"
    action="generate_postgresql_query"
    :parameters="{ kind: target?.kind, id: target?.id, table }"
    error-name="dataSource"
    :apply-result="apply"
    :undo-result="undo"
    @active="onActive"
    @done="onDone"
  >
    <template #before-prompt="{ prompt, fill }">
      <div v-if="!consented" class="postgresql-query-kuma-prompt__consent">
        <Checkbox v-model="consented">
          {{ $t('postgresqlQueryKumaPrompt.consent') }}
          <!-- A link in a label doesn't tick its box when followed. -->
          <a
            :href="docsUrl"
            target="_blank"
            rel="noopener noreferrer"
            class="postgresql-query-kuma-prompt__learn-more"
          >
            {{ $t('postgresqlQueryKumaPrompt.learnMore') }}
          </a>
        </Checkbox>
      </div>
      <div v-else class="postgresql-query-kuma-prompt__field">
        <label class="postgresql-query-kuma-prompt__label">
          {{ $t('postgresqlQueryKumaPrompt.tableLabel') }}
        </label>
        <Dropdown
          v-model="table"
          class="postgresql-query-kuma-prompt__dropdown"
          size="small"
          :disabled="loadingTables || !tables.length"
          :placeholder="
            loadingTables
              ? $t('postgresqlQueryKumaPrompt.loadingTables')
              : $t('postgresqlQueryKumaPrompt.chooseTable')
          "
          :search-text="$t('postgresqlQueryKumaPrompt.searchTables')"
        >
          <DropdownItem
            v-for="name in tables"
            :key="name"
            :name="name"
            :value="name"
          />
        </Dropdown>
      </div>
      <div
        v-if="consented && table && (loadingIdeas || ideas.length)"
        class="postgresql-query-kuma-prompt__field"
      >
        <span :id="ideasLabelId" class="postgresql-query-kuma-prompt__label">
          <span
            v-if="loadingIdeas"
            class="loading postgresql-query-kuma-prompt__spinner"
            aria-hidden="true"
          ></span>
          {{
            loadingIdeas
              ? $t('postgresqlQueryKumaPrompt.loadingIdeas', { table })
              : $t('postgresqlQueryKumaPrompt.ideasLabel', { table })
          }}
        </span>
        <span
          v-if="!loadingIdeas && noKumaIdeas"
          class="postgresql-query-kuma-prompt__note"
        >
          {{ $t('postgresqlQueryKumaPrompt.noKumaIdeas') }}
        </span>
        <div
          v-if="loadingIdeas"
          role="status"
          :aria-labelledby="ideasLabelId"
          class="postgresql-query-kuma-prompt__ideas"
        >
          <span
            v-for="row in 3"
            :key="row"
            class="postgresql-query-kuma-prompt__idea postgresql-query-kuma-prompt__idea--loading"
          >
            <span class="postgresql-query-kuma-prompt__skeleton"></span>
            <span
              class="postgresql-query-kuma-prompt__skeleton postgresql-query-kuma-prompt__skeleton--wide"
            ></span>
          </span>
        </div>
        <div
          v-else
          role="radiogroup"
          :aria-labelledby="ideasLabelId"
          class="postgresql-query-kuma-prompt__ideas"
        >
          <button
            v-for="idea in [...ideas, somethingElse]"
            :key="idea.key"
            type="button"
            role="radio"
            :aria-checked="chosenIdea(prompt) === idea.key"
            class="postgresql-query-kuma-prompt__idea"
            :class="{
              'postgresql-query-kuma-prompt__idea--chosen':
                chosenIdea(prompt) === idea.key,
            }"
            @click="chooseIdea(idea, fill)"
          >
            <span class="postgresql-query-kuma-prompt__idea-title">
              {{ idea.label }}
            </span>
            <span class="postgresql-query-kuma-prompt__idea-description">
              {{ idea.description }}
            </span>
          </button>
        </div>
      </div>
    </template>
  </KumaInlinePrompt>
</template>

<script setup>
import {
  computed,
  inject,
  onBeforeUnmount,
  ref,
  toValue,
  useId,
  watch,
} from 'vue'
import KumaInlinePrompt from '@baserow_enterprise/components/assistant/KumaInlinePrompt'
import AssistantService from '@baserow_enterprise/services/assistant'
import PostgreSQLIntegrationService from '@baserow/modules/integrations/postgresql/services/postgresqlIntegration'

/**
 * Lets the user have Kuma write the query of a PostgreSQL data source, from a
 * table of its database and a request in their own words. The user first agrees
 * to share the structure of the table they pick; Kuma then suggests what to ask,
 * from the table and the data of the page, and writes the query of the request.
 * When Kuma has no ideas, one basic idea is shown: the latest rows. The tables
 * are read from the database with the integration's credentials.
 *
 * Kuma doesn't save the query: it's put in the editor, which saves it like any
 * other change, and undo puts the previous query back.
 */
const MAX_IDEAS = 4
// Past this, the basic idea is shown instead of waiting for Kuma's.
const KUMA_IDEAS_TIMEOUT_MS = 8000
// The docs page explaining what Kuma shares with the AI model, and what not.
const docsUrl = 'https://baserow.io/user-docs/write-sql-with-kuma'

const app = useNuxtApp()
const t = (key, values) => app.$i18n.t(key, values)

const injectedTarget = inject('serviceFilterTarget', null)
const target = computed(() => toValue(injectedTarget))
const queryForm = inject('postgresqlQueryForm', null)

const tables = ref([])
const loadingTables = ref(false)
const tablesError = ref('')
const table = ref(null)
const consented = ref(false)
// Kuma's ideas by table, while the card is open, `{ title, request }`.
const kumaIdeas = ref({})
const kumaPrompt = ref(null)
const ideasLabelId = useId()
// Whether "Something else" was picked, so it stays chosen while the request is
// still empty.
const writingOwn = ref(false)
// The query Kuma put in the editor, while its summary and undo are shown.
const appliedQuery = ref(null)

const service = () => PostgreSQLIntegrationService(app.$client)

/**
 * The tables are read each time the card opens, as the integration may have
 * changed. Closing the card forgets the consent and Kuma's ideas.
 */
async function onActive(active) {
  // The query is folded while the card is open, to keep the form short.
  queryForm?.fold?.(active ? t('postgresqlQueryKumaPrompt.folded') : '')
  if (!active) {
    consented.value = false
    kumaIdeas.value = {}
    abortKumaIdeas()
    return
  }
  if (!target.value?.id) {
    return
  }
  loadingTables.value = true
  tablesError.value = ''
  try {
    const { data } = await service().getTables(target.value)
    tables.value = data.tables
    if (!data.tables.includes(table.value)) {
      table.value = null
    }
  } catch (error) {
    tables.value = []
    if (!error.handler) {
      throw error
    }
    tablesError.value = error.handler.getMessage('dataSource').message
    error.handler.handled()
  } finally {
    loadingTables.value = false
  }
}

watch(table, () => {
  writingOwn.value = false
})

// The requests for ideas still waited for, to stop them once not needed.
const kumaIdeasRequests = new Set()

function abortKumaIdeas() {
  kumaIdeasRequests.forEach((controller) => controller.abort())
  kumaIdeasRequests.clear()
}

onBeforeUnmount(abortKumaIdeas)

/**
 * Asks Kuma for ideas about the table, once the user agreed to share it. When
 * Kuma fails or is slow, it has none, and the basic idea is shown.
 */
async function loadKumaIdeas(name) {
  if (!name || !consented.value || name in kumaIdeas.value) {
    return
  }
  kumaIdeas.value = { ...kumaIdeas.value, [name]: null }
  const controller = new AbortController()
  kumaIdeasRequests.add(controller)
  let timeout
  const request = AssistantService(app.$client)
    .runAction(
      'suggest_postgresql_queries',
      '',
      { kind: target.value.kind, id: target.value.id, table: name },
      { signal: controller.signal }
    )
    .then(({ result }) => result.ideas)
    .catch((error) => {
      error.handler?.handled()
      return []
    })
  const slow = new Promise((resolve) => {
    timeout = setTimeout(() => resolve([]), KUMA_IDEAS_TIMEOUT_MS)
  })
  const ideas = await Promise.race([request, slow])
  clearTimeout(timeout)
  // A slow answer is never shown: stop waiting for it.
  controller.abort()
  kumaIdeasRequests.delete(controller)
  if (kumaIdeas.value[name] === null) {
    kumaIdeas.value = { ...kumaIdeas.value, [name]: ideas }
  }
}

watch([table, consented], ([name]) => loadKumaIdeas(name))

const loadingIdeas = computed(
  () => Boolean(table.value) && kumaIdeas.value[table.value] === null
)

// Whether Kuma had no ideas for the table, because it failed, was slow or found
// none, so the basic idea is shown instead.
const noKumaIdeas = computed(
  () =>
    Boolean(table.value) &&
    !loadingIdeas.value &&
    !(kumaIdeas.value[table.value] || []).length
)

/**
 * Kuma's ideas, or, when it has none, the latest rows of the table. Each idea
 * is described by the request it writes.
 */
const ideas = computed(() => {
  if (!consented.value || !table.value || loadingIdeas.value) {
    return []
  }
  const fromKuma = (kumaIdeas.value[table.value] || []).map((idea, index) => ({
    key: `kuma_${index}`,
    label: idea.title,
    description: idea.request,
    prompt: idea.request,
  }))
  if (fromKuma.length) {
    return fromKuma.slice(0, MAX_IDEAS)
  }
  const values = { table: table.value }
  const prompt = t('postgresqlQueryKumaPrompt.ideaLatestPrompt', values)
  return [
    {
      key: 'latest',
      label: t('postgresqlQueryKumaPrompt.ideaLatest', values),
      description: prompt,
      prompt,
    },
  ]
})

const somethingElse = computed(() => ({
  key: 'something_else',
  label: t('postgresqlQueryKumaPrompt.somethingElse'),
  description: t('postgresqlQueryKumaPrompt.somethingElseDescription'),
  prompt: '',
}))

/**
 * The idea the request was written from, or "Something else" once it's the
 * user's own words.
 */
function chosenIdea(prompt) {
  const request = prompt.trim()
  const idea = ideas.value.find((idea) => idea.prompt === request)
  if (idea) {
    return idea.key
  }
  return request || writingOwn.value ? somethingElse.value.key : null
}

function chooseIdea(idea, fill) {
  writingOwn.value = idea.key === somethingElse.value.key
  fill(idea.prompt)
}

function onDone() {
  consented.value = false
  writingOwn.value = false
}

/**
 * Puts the query Kuma wrote in the editor, with its values and shape.
 */
function apply(result) {
  queryForm.apply(result)
  appliedQuery.value = result.query
  const returns = result.returns_list
    ? t('postgresqlQueryKumaPrompt.listOfRows')
    : t('postgresqlQueryKumaPrompt.oneRow')
  const values = result.parameters.map(({ name }) => `:${name}`).join(', ')
  return {
    changed: true,
    details: values
      ? t('postgresqlQueryKumaPrompt.doneDetailsWithValues', {
          returns,
          values,
        })
      : t('postgresqlQueryKumaPrompt.doneDetails', { returns }),
  }
}

function undo() {
  appliedQuery.value = null
  queryForm.undo()
}

// Undo puts the previous query back, which would also lose the user's own
// changes once they edit Kuma's, so the summary and its undo go away.
watch(
  () => toValue(queryForm?.query),
  (query) => {
    if (appliedQuery.value !== null && query !== appliedQuery.value) {
      appliedQuery.value = null
      kumaPrompt.value?.dismiss()
    }
  }
)
</script>
