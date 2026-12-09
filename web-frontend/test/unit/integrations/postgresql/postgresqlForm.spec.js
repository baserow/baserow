import flushPromises from 'flush-promises'

import PostgreSQLForm from '@baserow/modules/integrations/postgresql/components/integrations/PostgreSQLForm'
import { TestApp } from '@baserow/test/helpers/testApp'

const TEST_URL = '/integrations/postgresql/7/test/'
const UNSAVED_TEST_URL = '/integrations/postgresql/test/'

const savedIntegration = (extra = {}) => ({
  id: 7,
  type: 'postgresql',
  host: 'db.example.com',
  port: 5432,
  database: 'shop',
  username: 'reader',
  has_password: true,
  sslmode: 'require',
  ...extra,
})

describe('PostgreSQL integration form', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  async function mountComponent(props = {}) {
    return await testApp.mount(PostgreSQLForm, {
      props: {
        application: { id: 1, workspace: { id: 1 } },
        ...props,
      },
    })
  }

  const inputs = (wrapper) => wrapper.findAll('.form-input__input')
  const testButton = (wrapper) =>
    wrapper
      .findAll('button')
      .find((button) => button.text() === 'postgresqlForm.testConnection')
  const status = (wrapper) => wrapper.find('.postgresql-form__test-status')

  test('submits a new connection with its password', async () => {
    const wrapper = await mountComponent()
    const [host, port, database, username, password] = inputs(wrapper)

    await host.setValue('db.example.com')
    await port.setValue('6543')
    await database.setValue('shop')
    await username.setValue('reader')
    await password.setValue('secret')
    wrapper.vm.submit()
    await flushPromises()

    expect(wrapper.findAll('.control__messages--error')).toHaveLength(0)
    expect(wrapper.emitted('submitted')).toEqual([
      [
        {
          host: 'db.example.com',
          port: 6543,
          database: 'shop',
          username: 'reader',
          password: 'secret',
          sslmode: 'prefer',
        },
      ],
    ])
  })

  test('requires the host, database and username', async () => {
    const wrapper = await mountComponent()

    wrapper.vm.submit()
    await flushPromises()

    expect(wrapper.findAll('.control__messages--error')).toHaveLength(3)
    expect(wrapper.emitted('submitted')).toBeUndefined()
  })

  test('keeps the saved password when it is not retyped', async () => {
    const wrapper = await mountComponent({ defaultValues: savedIntegration() })
    const password = inputs(wrapper).at(4)

    expect(password.attributes('type')).toBe('password')
    expect(password.element.value).toBe('')
    expect(password.attributes('placeholder')).toBe(
      'postgresqlForm.passwordKeepPlaceholder'
    )

    wrapper.vm.submit()
    await flushPromises()

    expect(wrapper.emitted('submitted')[0][0]).not.toHaveProperty('password')
  })

  test('keeps the saved password when it is typed and cleared', async () => {
    const wrapper = await mountComponent({ defaultValues: savedIntegration() })
    const password = inputs(wrapper).at(4)

    await password.setValue('typo')
    await password.setValue('')
    wrapper.vm.submit()
    await flushPromises()

    expect(wrapper.emitted('submitted')[0][0]).not.toHaveProperty('password')
  })

  test('describes each SSL mode', async () => {
    const wrapper = await mountComponent()
    const descriptions = wrapper
      .findAll('.select__item-description')
      .map((description) => description.text())

    expect(descriptions).toEqual([
      'postgresqlForm.sslmodeDisable',
      'postgresqlForm.sslmodeAllow',
      'postgresqlForm.sslmodePrefer',
      'postgresqlForm.sslmodeRequire',
      'postgresqlForm.sslmodeVerifyCa',
      'postgresqlForm.sslmodeVerifyFull',
    ])
  })

  test('tests a new connection before it is saved', async () => {
    testApp.mock.onPost(UNSAVED_TEST_URL).reply(200, { server_version: '16.4' })
    const wrapper = await mountComponent()
    const [host, , database, username, password] = inputs(wrapper)

    await host.setValue('db.example.com')
    await database.setValue('shop')
    await username.setValue('reader')
    await password.setValue('secret')
    await testButton(wrapper).trigger('click')
    await flushPromises()

    expect(testApp.mock.history.post).toHaveLength(1)
    expect(JSON.parse(testApp.mock.history.post[0].data)).toEqual({
      application_id: 1,
      host: 'db.example.com',
      port: 5432,
      database: 'shop',
      username: 'reader',
      password: 'secret',
      sslmode: 'prefer',
    })
    expect(status(wrapper).classes()).toContain(
      'postgresql-form__test-status--success'
    )
    expect(status(wrapper).text()).toBe('postgresqlForm.testConnected')
  })

  test('asks for the required settings before testing', async () => {
    const wrapper = await mountComponent()

    await testButton(wrapper).trigger('click')
    await flushPromises()

    expect(testApp.mock.history.post).toHaveLength(0)
    expect(wrapper.findAll('.control__messages--error')).toHaveLength(3)
  })

  test('tests a saved integration with the changes in the form', async () => {
    testApp.mock.onPost(TEST_URL).reply(200, { server_version: '16.4' })
    const wrapper = await mountComponent({ defaultValues: savedIntegration() })

    await inputs(wrapper).at(2).setValue('other')
    await testButton(wrapper).trigger('click')
    await flushPromises()

    expect(JSON.parse(testApp.mock.history.post[0].data)).toEqual({
      host: 'db.example.com',
      port: 5432,
      database: 'other',
      username: 'reader',
      password: '',
      sslmode: 'require',
    })
    expect(status(wrapper).text()).toBe('postgresqlForm.testConnected')
  })

  test('forgets the result when the settings change', async () => {
    testApp.mock.onPost(TEST_URL).reply(200, { server_version: '16.4' })
    const wrapper = await mountComponent({ defaultValues: savedIntegration() })

    await testButton(wrapper).trigger('click')
    await flushPromises()
    expect(status(wrapper).exists()).toBe(true)

    await inputs(wrapper).at(0).setValue('other.example.com')
    expect(status(wrapper).exists()).toBe(false)
  })

  test('shows why the connection failed', async () => {
    testApp.mock.onPost(TEST_URL).reply(400, {
      error: 'ERROR_POSTGRESQL_CONNECTION_FAILED',
      detail: 'Could not connect to the PostgreSQL database.',
    })
    const wrapper = await mountComponent({ defaultValues: savedIntegration() })

    await testButton(wrapper).trigger('click')
    await flushPromises()

    expect(status(wrapper).classes()).toContain(
      'postgresql-form__test-status--error'
    )
    expect(status(wrapper).text()).toBe(
      'Could not connect to the PostgreSQL database.'
    )
  })

  test('asks for the password again for another host', async () => {
    testApp.mock.onPost(TEST_URL).reply(400, {
      error: 'ERROR_INTEGRATION_CREDENTIAL_REQUIRED',
      detail: 'The credential must be provided again.',
    })
    const wrapper = await mountComponent({ defaultValues: savedIntegration() })

    await inputs(wrapper).at(0).setValue('other.example.com')
    await testButton(wrapper).trigger('click')
    await flushPromises()

    expect(status(wrapper).text()).toBe('postgresqlForm.testPasswordRequired')
  })
})
