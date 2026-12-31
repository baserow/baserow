import { mount, flushPromises } from '@vue/test-utils'

import {
  expectsValue,
  joinQuery,
  nextValueKey,
  splitQuery,
  valuesInText,
} from '@baserow/modules/integrations/postgresql/postgresqlQuery'
import PostgreSQLQueryEditor from '@baserow/modules/integrations/postgresql/components/services/PostgreSQLQueryEditor'

describe('postgresqlQuery', () => {
  test('a placeholder with a parameter is a value', () => {
    const pieces = splitQuery(
      'select :value_1::int, :other from t where a = :value_2',
      ['value_1', 'value_2']
    )

    expect(pieces).toEqual([
      { text: 'select ' },
      { key: 'value_1' },
      { text: '::int, :other from t where a = ' },
      { key: 'value_2' },
    ])
    expect(joinQuery(pieces)).toBe(
      'select :value_1::int, :other from t where a = :value_2'
    )
  })

  test('a new value gets the next free key', () => {
    expect(nextValueKey([])).toBe('value_1')
    expect(nextValueKey(['value_1', 'value_3', 'name'])).toBe('value_4')
  })

  test.each([
    ["x like '%:value_1%'"],
    ["x = 'it''s :value_1'"],
    ['select "a:value_1"'],
    ['x -- :value_1'],
    ['/* :value_1 */ x'],
    ['select $$ :value_1 $$'],
    ['select $tag$ :value_1 $tag$'],
  ])('a value in %s is text', (query) => {
    expect(valuesInText(query, ['value_1'])).toEqual(new Set(['value_1']))
  })

  test.each([
    ['x = :value_1'],
    ["x like '%' || :value_1 || '%'"],
    ["x = 'it''s' || :value_1"],
    ['select $t$ a $t$, :value_1'],
    ['x::int = :value_1'],
    ["x = ':other'"],
  ])('a value in %s is a value', (query) => {
    expect(valuesInText(query, ['value_1'])).toEqual(new Set())
  })
})

describe('expectsValue', () => {
  test.each([
    ['select * from t where id ='],
    ['select * from t where id = '],
    ['where a <> '],
    ['where a >='],
    ["select 'a' ||"],
    ['select price * '],
    ['select price *'],
    ['select (a + b) * '],
    ['select 2 *'],
    ['where name like '],
    ['where name NOT ILIKE '],
    ['where id in '],
    ['where id in ('],
    ['where id in (1, '],
    ['select coalesce('],
    ['limit '],
    ['offset '],
    ['where n between '],
    ['where n between 1 and '],
    ['case when '],
    ['case when a then '],
    ['case when a then 1 else '],
    ['where a is distinct from '],
    ["where a = 'it''s' and b ="],
    ['where a = 1 -- note\n and b = '],
  ])('a value goes after %j', (text) => {
    expect(expectsValue(text)).toBe(true)
  })

  test.each([
    [''],
    ['select id'],
    ['select id, '],
    ['select * from a join b on a.id = b.id'],
    ['select * from a join b on a.id = b.id '],
    ['where n between 1 and 2 and '],
    ['where a = 1 and '],
    ["where name = '"],
    ["where name = 'a = "],
    ["where name = 'it''s = "],
    ['where a = 1 -- b = '],
    ['/* a = '],
    ['select $$ a = '],
    ['select "a = '],
    ['select x::'],
    ['select *'],
    ['select * '],
    ['select distinct *'],
    ['select id, *'],
    ['select t.*'],
    ['select count(*'],
    ['where id in'],
    ['select * from a inner'],
    ['limit'],
  ])('no value goes after %j', (text) => {
    expect(expectsValue(text)).toBe(false)
  })
})

describe('PostgreSQLQueryEditor', () => {
  const mountEditor = (props) =>
    mount(PostgreSQLQueryEditor, {
      props,
      global: {
        mocks: { $t: (key) => key, $registry: { get: () => null } },
      },
    })

  test('the data picked is a value at the cursor', async () => {
    const wrapper = mountEditor({ query: 'select ', parameters: [] })
    await flushPromises()

    wrapper.vm.editor.commands.focus('end')
    wrapper.vm.insertData({ path: 'user.username' })
    await flushPromises()

    expect(wrapper.emitted('update:query').at(-1)[0]).toBe('select :value_1')
    expect(wrapper.emitted('update:parameters').at(-1)[0]).toMatchObject([
      {
        key: 'value_1',
        value: { formula: "get('user.username')", mode: 'simple' },
      },
    ])
    wrapper.unmount()
  })

  test('the data picked replaces the selected value', async () => {
    const wrapper = mountEditor({
      query: 'select :value_1',
      parameters: [
        { key: 'value_1', value: { formula: "'a'", mode: 'simple' } },
      ],
    })
    await flushPromises()

    await wrapper.find('.postgresql-query-value').trigger('click')
    wrapper.vm.insertData({ path: 'user.id' })
    await flushPromises()

    expect(wrapper.emitted('update:query')).toBeUndefined()
    expect(wrapper.emitted('update:parameters').at(-1)[0]).toMatchObject([
      { key: 'value_1', value: { formula: "get('user.id')" } },
    ])
    wrapper.unmount()
  })

  test('undoing the removal of a value brings its data back', async () => {
    const parameters = [
      { key: 'value_1', value: { formula: "get('user.id')", mode: 'simple' } },
    ]
    const wrapper = mountEditor({ query: 'select :value_1', parameters })
    await flushPromises()

    wrapper.vm.removeValue('value_1')
    await wrapper.setProps({
      query: wrapper.emitted('update:query').at(-1)[0],
      parameters: wrapper.emitted('update:parameters').at(-1)[0],
    })
    expect(wrapper.props('parameters')).toEqual([])

    wrapper.vm.editor.commands.undo()
    await flushPromises()

    expect(wrapper.emitted('update:query').at(-1)[0]).toBe('select :value_1')
    expect(wrapper.emitted('update:parameters').at(-1)[0]).toEqual(parameters)
    wrapper.unmount()
  })

  test('removing a value removes its parameter', async () => {
    const wrapper = mountEditor({
      query: 'select :value_1, :value_2',
      parameters: [
        { key: 'value_1', value: { formula: "'a'", mode: 'simple' } },
        { key: 'value_2', value: { formula: "'b'", mode: 'simple' } },
      ],
    })
    await flushPromises()

    expect(wrapper.findAll('.postgresql-query-value')).toHaveLength(2)
    wrapper.vm.removeValue('value_1')
    await flushPromises()

    expect(wrapper.emitted('update:query').at(-1)[0]).toBe('select , :value_2')
    expect(wrapper.emitted('update:parameters').at(-1)[0]).toMatchObject([
      { key: 'value_2' },
    ])
    wrapper.unmount()
  })
})
