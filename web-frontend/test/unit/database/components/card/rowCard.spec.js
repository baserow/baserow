import { TestApp } from '@baserow/test/helpers/testApp'
import RowCard from '@baserow/modules/database/components/card/RowCard'
import RowCardFieldBoolean from '@baserow/modules/database/components/card/RowCardFieldBoolean'

const fields = [
  { id: 2, name: 'Website', type: 'url', primary: false },
  { id: 1, name: 'Name', type: 'text', primary: true },
]

describe('RowCard', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const mountCard = (props) =>
    testApp.mount(RowCard, {
      props: { fields, workspaceId: 1, ...props },
      attachTo: document.body,
      global: {
        mocks: { $t: (key, params) => `${key} ${Object.values(params ?? {})}` },
      },
    })

  test('the first tab stop of a card is named after the primary field', async () => {
    const wrapper = await mountCard({
      row: { id: 7, field_1: 'Ann', field_2: 'https://baserow.io' },
    })

    expect(wrapper.find('a[href], button').text()).toBe('rowCard.open Ann')
  })

  test('Tab from the open button and Shift+Tab into the card reach its link', async () => {
    const wrapper = await mountCard({
      row: { id: 7, field_1: 'Ann', field_2: 'https://baserow.io' },
    })
    wrapper
      .find('button')
      .element.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Tab', bubbles: true })
      )
    wrapper.vm.focus(true)

    expect(wrapper.emitted('tab-out')).toBeUndefined()
    expect(document.activeElement).toBe(wrapper.find('a[href]').element)
  })

  test.each([
    ['an empty name', fields, { id: 7, field_1: '' }],
    [
      'a file field first and no values',
      [{ id: 3, name: 'Files', type: 'file', primary: true }],
      { id: 7 },
    ],
  ])('names the card after the row id for %s', async (_, cardFields, row) => {
    const wrapper = await mountCard({ fields: cardFields, row })

    expect(wrapper.find('button').text()).toBe('rowCard.openRow 7')
  })

  test.each([
    [true, 'rowCardFieldBoolean.yes'],
    [false, 'rowCardFieldBoolean.no'],
  ])('a yes/no value of %s reads %s', async (value, text) => {
    const wrapper = await testApp.mount(RowCardFieldBoolean, {
      props: { value },
    })

    expect(wrapper.text()).toBe(text)
  })
})
