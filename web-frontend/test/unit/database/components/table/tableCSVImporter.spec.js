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

  test('keeps the chosen encoding for a file without a UTF-16 BOM', async () => {
    const wrapper = await testApp.mount(TableCSVImporter, {})
    wrapper.vm.encoding = 'windows-1252'
    wrapper.vm.values.filename = 'file.csv'
    // "ï»¿Name\nCafé" in Windows-1252, which starts with the UTF-8 BOM bytes.
    wrapper.vm.rawData = new Uint8Array([
      0xef, 0xbb, 0xbf, 0x4e, 0x61, 0x6d, 0x65, 0x0a, 0x43, 0x61, 0x66, 0xe9,
    ]).buffer
    await wrapper.vm.reload()
    const { header, previewData } = wrapper.emitted('data').at(-1)[0]
    expect(header).toEqual(['ï»¿Name'])
    expect(previewData).toEqual([['Café']])
  })

  test('hides the NUL warning as soon as another file is chosen', async () => {
    const { wrapper } = await importFile(withPrefix([], utf16le(csv)))
    wrapper.vm.select({
      target: { files: [new File([csv], 'clean.csv', { type: 'text/csv' })] },
    })
    await wrapper.vm.$nextTick()
    expect(wrapper.find('.alert--warning').exists()).toBe(false)
  })
})
