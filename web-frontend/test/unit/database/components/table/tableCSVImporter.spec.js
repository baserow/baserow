import { TestApp } from '@baserow/test/helpers/testApp'
import TableCSVImporter from '@baserow/modules/database/components/table/TableCSVImporter'

const csv = 'Name,Notes\nAlice,first\n'

const utf16le = (text) => {
  const bytes = new Uint8Array(text.length * 2)
  for (let i = 0; i < text.length; i++) {
    bytes[i * 2] = text.charCodeAt(i)
  }
  return bytes
}

const withPrefix = (prefix, bytes) =>
  new Uint8Array([...prefix, ...bytes]).buffer

describe('TableCSVImporter', () => {
  let testApp

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const importFile = async (buffer) => {
    const wrapper = await testApp.mount(TableCSVImporter, {})
    wrapper.vm.values.filename = 'file.csv'
    wrapper.vm.rawData = buffer
    await wrapper.vm.reload()
    await wrapper.vm.$nextTick()
    const header = wrapper.emitted('data').at(-1)[0].header
    return { wrapper, header }
  }

  test('decodes a UTF-16 file with a byte order mark', async () => {
    const { wrapper, header } = await importFile(
      withPrefix([0xff, 0xfe], utf16le(csv))
    )
    expect(header).toEqual(['Name', 'Notes'])
    expect(wrapper.find('.alert--warning').exists()).toBe(false)
  })

  test('warns about a file with NUL characters', async () => {
    const { wrapper } = await importFile(withPrefix([], utf16le(csv)))
    expect(wrapper.find('.alert--warning').exists()).toBe(true)
  })
})
