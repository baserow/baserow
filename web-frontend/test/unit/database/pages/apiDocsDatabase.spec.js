import flushPromises from 'flush-promises'
import { TestApp } from '@baserow/test/helpers/testApp'
import APIDocsDatabase from '@baserow/modules/database/pages/APIDocsDatabase'

describe('Database API docs page', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    testApp.authenticate({ id: 1, preferences: {} })
    testApp.mock.onGet('/auth-provider/login-options/').reply(200, {})
  })

  afterEach(async () => {
    vi.restoreAllMocks()
    await testApp.afterEach()
  })

  test('menu links jump to their section only once the page has loaded', async () => {
    const { mockServer } = testApp
    const clients = mockServer.createTable(1, 'Clients')
    const projects = mockServer.createTable(2, 'Projects')
    const { application } =
      await mockServer.createAppAndWorkspaceWithMultipleTables([
        clients,
        projects,
      ])
    let releaseFields
    const fieldsHeld = new Promise((resolve) => {
      releaseFields = resolve
    })
    testApp.mock
      .onGet(/\/database\/fields\/table\/\d+\//)
      .reply(() =>
        fieldsHeld.then(() => [
          200,
          [{ id: 1, name: 'Name', type: 'text', primary: true }],
        ])
      )
    const scrollTop = vi.fn()
    vi.spyOn(document.documentElement, 'scrollTop', 'set').mockImplementation(
      scrollTop
    )

    const errorHandler = vi.fn()
    const wrapper = await testApp.mount(APIDocsDatabase, {
      route: `/api-docs/database/${application.id}`,
      global: { config: { errorHandler } },
    })
    const projectsLink = () =>
      wrapper
        .findAll('.api-docs__nav-link')
        .find((link) => link.text().endsWith(`(id: ${projects.id})`))

    await projectsLink().trigger('click')
    await wrapper.findAll('.api-docs__nav-link').at(-1).trigger('click')
    expect(wrapper.find('.skeleton').exists()).toBe(true)
    expect(errorHandler).not.toHaveBeenCalled()
    expect(scrollTop).not.toHaveBeenCalled()

    releaseFields()
    await flushPromises()
    const section = document.getElementById(`section-table-${projects.id}`)
    vi.spyOn(section, 'offsetTop', 'get').mockReturnValue(500)
    await projectsLink().trigger('click')

    expect(scrollTop).toHaveBeenCalledWith(480)
    expect(errorHandler).not.toHaveBeenCalled()
  })
})
