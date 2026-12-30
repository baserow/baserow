import { afterEach, beforeEach, describe, expect, test } from 'vitest'

import { TestApp } from '@baserow/test/helpers/testApp'
import { updateJob } from '@baserow/test/helpers/store'

describe('DuplicateApplicationJobType', () => {
  let testApp = null
  let store = null

  const workspace = { id: 1, name: 'Workspace' }
  const database = (id) => ({
    id,
    name: `Database ${id}`,
    type: 'database',
    order: id,
    workspace,
    tables: [],
  })

  beforeEach(async () => {
    testApp = new TestApp()
    store = testApp.store
    await store.dispatch('job/forceCreate', {
      id: 10,
      type: 'duplicate_application',
      state: 'started',
      original_application: database(1),
      duplicated_application: null,
    })
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  test('adds the duplicated application when the job is finished', async () => {
    await updateJob(store, 10, {
      state: 'finished',
      duplicated_application: database(2),
    })

    expect(store.getters['application/get'](2).name).toBe('Database 2')
    expect(store.state.toast.items.map((toast) => toast.message)).toEqual([
      'Database 2',
    ])
    expect(store.getters['job/get'](10)).toBeUndefined()
  })

  test('removes a finished job without accessible applications', async () => {
    await updateJob(store, 10, {
      state: 'finished',
      original_application: null,
      duplicated_application: null,
    })

    expect(store.getters['application/getAll']).toHaveLength(0)
    expect(store.state.toast.items).toHaveLength(0)
    expect(store.getters['job/get'](10)).toBeUndefined()
  })

  test('a running job without accessible application is in no workspace', async () => {
    const jobType = testApp.nuxtApp.$registry.get(
      'job',
      'duplicate_application'
    )
    expect(
      jobType.isJobPartOfWorkspace(store.getters['job/get'](10), workspace)
    ).toBe(true)

    await updateJob(store, 10, { original_application: null })

    const job = store.getters['job/get'](10)
    expect(jobType.isJobPartOfWorkspace(job, workspace)).toBe(false)
    expect(jobType.isJobPartOfWorkspace(job, {})).toBe(false)
    expect(jobType.getIconClass(job)).toBe('iconoir-database')
  })
})
