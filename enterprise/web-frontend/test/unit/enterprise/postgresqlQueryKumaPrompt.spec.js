import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { ref } from 'vue'

import PostgreSQLQueryKumaPrompt from '@baserow_enterprise/components/assistant/PostgreSQLQueryKumaPrompt'

// The prompt itself is tested with `KumaInlinePrompt`. These tests cover what the
// query form adds: the tables, the ideas, the consent and applying the query.
const mocks = vi.hoisted(() => ({
  runAction: vi.fn(),
  getTables: vi.fn(),
}))

vi.mock('vuex', async (importOriginal) => ({
  ...(await importOriginal()),
  useStore: () => ({
    getters: { 'workspace/getSelected': { id: 1 } },
    dispatch: vi.fn(),
  }),
}))

vi.mock('@baserow_enterprise/utils/assistant', () => ({
  isAssistantAvailable: () => true,
}))

vi.mock('@baserow_enterprise/services/assistant', () => ({
  default: () => ({ runAction: mocks.runAction }),
}))

vi.mock(
  '@baserow/modules/integrations/postgresql/services/postgresqlIntegration',
  () => ({
    default: () => ({
      getTables: mocks.getTables,
    }),
  })
)

const TARGET = { kind: 'builder_data_source', id: 12 }

const KUMA_IDEAS = [
  {
    title: 'Late orders',
    request: 'The orders placed more than a week ago',
    uses: [],
  },
]

/**
 * Answers the assistant's actions: Kuma's ideas with `ideas`, a query with
 * `query`.
 */
function answer({ ideas = Promise.resolve(KUMA_IDEAS), query = null } = {}) {
  mocks.runAction.mockImplementation((action) =>
    action === 'suggest_postgresql_queries'
      ? ideas.then((ideas) => ({
          changed: false,
          summary: '',
          result: { ideas },
        }))
      : Promise.resolve(query)
  )
}

async function mount(query = 'SELECT * FROM orders') {
  const queryForm = {
    query: ref(query),
    apply: vi.fn(),
    undo: vi.fn(),
    fold: vi.fn(),
  }
  const wrapper = await mountSuspended(PostgreSQLQueryKumaPrompt, {
    global: {
      provide: {
        serviceFilterTarget: TARGET,
        postgresqlQueryForm: queryForm,
      },
      stubs: {
        Dropdown: {
          props: ['modelValue', 'disabled'],
          template:
            '<input class="dropdown-stub" :value="modelValue" :disabled="disabled" @input="$emit(\'update:modelValue\', $event.target.value)" />',
        },
        DropdownItem: true,
      },
    },
  })
  return { wrapper, queryForm }
}

async function open(wrapper) {
  await wrapper.find('.kuma-inline-prompt__link').trigger('click')
  await flushPromises()
}

async function giveConsent(wrapper) {
  await wrapper
    .find('.postgresql-query-kuma-prompt__consent input')
    .setValue(true)
  await flushPromises()
}

async function pickTable(wrapper, table) {
  await wrapper.find('.dropdown-stub').setValue(table)
  await flushPromises()
}

/** Gives the consent and picks the orders table. */
async function consent(wrapper) {
  await giveConsent(wrapper)
  await pickTable(wrapper, 'orders')
}

const ideaRows = (wrapper) =>
  wrapper.findAll('.postgresql-query-kuma-prompt__idea')

const titles = (wrapper) =>
  ideaRows(wrapper).map((row) =>
    row.find('.postgresql-query-kuma-prompt__idea-title').text()
  )

const chosen = (wrapper) =>
  ideaRows(wrapper)
    .filter((row) => row.attributes('aria-checked') === 'true')
    .map((row) => row.find('.postgresql-query-kuma-prompt__idea-title').text())

const submitButton = (wrapper) =>
  wrapper.find('.kuma-inline-prompt__actions button:last-child')

describe('PostgreSQLQueryKumaPrompt', () => {
  beforeEach(() => {
    mocks.getTables.mockResolvedValue({
      data: { tables: ['customers', 'orders'] },
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    mocks.runAction.mockReset()
    mocks.getTables.mockReset()
  })

  test('shares nothing with Kuma before the consent', async () => {
    answer()
    const { wrapper } = await mount()

    await open(wrapper)

    // The tables are read from the database.
    expect(mocks.getTables).toHaveBeenCalledWith(TARGET)
    // Until the consent is given, only the consent is shown.
    const consentBox = () =>
      wrapper.find('.postgresql-query-kuma-prompt__consent')
    expect(consentBox().exists()).toBe(true)
    expect(wrapper.find('.dropdown-stub').exists()).toBe(false)
    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('.kuma-inline-prompt__footer').exists()).toBe(false)
    expect(ideaRows(wrapper)).toHaveLength(0)
    expect(mocks.runAction).not.toHaveBeenCalled()
    // What is shared is explained in the docs, linked from the consent.
    const learnMore = wrapper.find('.postgresql-query-kuma-prompt__learn-more')
    expect(learnMore.attributes('href')).toBe(
      'https://baserow.io/user-docs/write-sql-with-kuma'
    )
    expect(learnMore.attributes('target')).toBe('_blank')

    await giveConsent(wrapper)

    // Then the consent hides and the rest of the form shows, with no table
    // picked yet, so nothing is asked of Kuma.
    expect(consentBox().exists()).toBe(false)
    expect(wrapper.find('.dropdown-stub').element.value).toBe('')
    expect(wrapper.find('textarea').exists()).toBe(true)
    expect(mocks.runAction).not.toHaveBeenCalled()

    await pickTable(wrapper, 'orders')

    expect(mocks.runAction).toHaveBeenCalledWith(
      'suggest_postgresql_queries',
      '',
      { ...TARGET, table: 'orders' },
      { signal: expect.any(AbortSignal) }
    )
  })

  test("shows Kuma's ideas only", async () => {
    answer()
    const { wrapper } = await mount()
    await open(wrapper)
    await consent(wrapper)

    expect(titles(wrapper)).toEqual([
      'Late orders',
      'postgresqlQueryKumaPrompt.somethingElse',
    ])
    expect(wrapper.find('.postgresql-query-kuma-prompt__note').exists()).toBe(
      false
    )
  })

  test('shows the latest rows when Kuma has no ideas', async () => {
    answer({ ideas: Promise.resolve([]) })
    const { wrapper } = await mount()
    await open(wrapper)
    await consent(wrapper)

    expect(titles(wrapper)).toEqual([
      'postgresqlQueryKumaPrompt.ideaLatest',
      'postgresqlQueryKumaPrompt.somethingElse',
    ])
    expect(wrapper.find('.postgresql-query-kuma-prompt__note').text()).toBe(
      'postgresqlQueryKumaPrompt.noKumaIdeas'
    )
  })

  test('shows the latest rows when Kuma is slow', async () => {
    let resolve
    answer({ ideas: new Promise((done) => (resolve = done)) })
    vi.useFakeTimers()
    const { wrapper } = await mount()
    await open(wrapper)
    await consent(wrapper)

    expect(
      wrapper.findAll('.postgresql-query-kuma-prompt__idea--loading')
    ).toHaveLength(3)
    expect(
      wrapper.find('.postgresql-query-kuma-prompt__label .loading').exists()
    ).toBe(true)

    await vi.advanceTimersByTimeAsync(8000)
    await flushPromises()

    expect(titles(wrapper)).toEqual([
      'postgresqlQueryKumaPrompt.ideaLatest',
      'postgresqlQueryKumaPrompt.somethingElse',
    ])

    // The slow request is stopped, and its late ideas don't change the list.
    const [, , , { signal }] = mocks.runAction.mock.calls.at(-1)
    expect(signal.aborted).toBe(true)
    resolve(KUMA_IDEAS)
    await flushPromises()
    expect(titles(wrapper)[0]).toBe('postgresqlQueryKumaPrompt.ideaLatest')
  })

  test('writes the request of the chosen idea, until it is edited', async () => {
    answer({ ideas: Promise.resolve([]) })
    const { wrapper } = await mount()
    await open(wrapper)
    await consent(wrapper)
    const textarea = wrapper.find('textarea')

    await ideaRows(wrapper)[0].trigger('click')

    expect(textarea.element.value).toBe(
      'postgresqlQueryKumaPrompt.ideaLatestPrompt'
    )
    expect(chosen(wrapper)).toEqual(['postgresqlQueryKumaPrompt.ideaLatest'])

    await textarea.setValue('every order of today')

    expect(chosen(wrapper)).toEqual(['postgresqlQueryKumaPrompt.somethingElse'])

    await ideaRows(wrapper)[0].trigger('click')
    await ideaRows(wrapper)[1].trigger('click')

    expect(textarea.element.value).toBe('')
    expect(chosen(wrapper)).toEqual(['postgresqlQueryKumaPrompt.somethingElse'])
  })

  test('folds the query while the card is open', async () => {
    answer()
    const { wrapper, queryForm } = await mount()

    await open(wrapper)
    expect(queryForm.fold).toHaveBeenLastCalledWith(
      'postgresqlQueryKumaPrompt.folded'
    )

    await wrapper.find('.kuma-inline-prompt__header button').trigger('click')
    await flushPromises()
    expect(queryForm.fold).toHaveBeenLastCalledWith('')
  })

  test('only sends a request once the consent is given', async () => {
    answer()
    const { wrapper } = await mount()
    await open(wrapper)

    expect(wrapper.find('textarea').exists()).toBe(false)
    expect(wrapper.find('.kuma-inline-prompt__footer').exists()).toBe(false)

    await consent(wrapper)
    await wrapper.find('textarea').setValue('every order')

    expect(submitButton(wrapper).attributes('disabled')).toBeUndefined()
  })

  test('puts the query Kuma wrote in the editor, and undoes it', async () => {
    const result = {
      query: 'SELECT id FROM orders WHERE id = :id',
      parameters: [{ name: 'id', formula: "get('page_parameter.id')" }],
      returns_list: false,
      summary: 'Gets the order in the page parameter.',
    }
    answer({ query: { changed: false, summary: result.summary, result } })
    const { wrapper, queryForm } = await mount()
    await open(wrapper)
    await consent(wrapper)
    await wrapper.find('textarea').setValue('the order in the page')

    await submitButton(wrapper).trigger('click')
    await flushPromises()

    expect(mocks.runAction).toHaveBeenLastCalledWith(
      'generate_postgresql_query',
      'the order in the page',
      { ...TARGET, table: 'orders' }
    )
    expect(queryForm.apply).toHaveBeenCalledWith(result)
    expect(wrapper.find('.kuma-inline-prompt__done-details').text()).toBe(
      'postgresqlQueryKumaPrompt.doneDetailsWithValues'
    )

    await wrapper
      .find('.kuma-inline-prompt__done-actions button')
      .trigger('click')

    expect(queryForm.undo).toHaveBeenCalled()
  })

  test('says why the tables could not be read', async () => {
    mocks.getTables.mockReset()
    mocks.getTables.mockRejectedValue({
      handler: {
        getMessage: () => ({ message: 'Could not connect.' }),
        handled: vi.fn(),
      },
    })
    const { wrapper } = await mount()

    await open(wrapper)

    expect(wrapper.find('.kuma-inline-prompt__notice--warning').text()).toBe(
      'Could not connect.'
    )
  })
})
