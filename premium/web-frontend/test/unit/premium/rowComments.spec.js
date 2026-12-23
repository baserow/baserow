import { PremiumTestApp } from '@baserow_premium_test/helpers/premiumTestApp'
import RowCommentsSidebar from '@baserow_premium/components/row_comments/RowCommentsSidebar'
import MockPremiumServer from '@baserow_premium_test/fixtures/mockPremiumServer'
import flushPromises from 'flush-promises'
import LiveRegion from '@baserow/modules/core/components/LiveRegion'
import { vi } from 'vitest'

async function openRowCommentSidebar(
  testApp,
  { tableId = 10, rowId = 20, workspaceId = 30 } = {}
) {
  testApp
    .getStore()
    .dispatch('workspace/forceCreate', { id: workspaceId, users: [] })

  return await testApp.mount(RowCommentsSidebar, {
    propsData: {
      database: { workspace: { id: workspaceId } },
      row: { id: rowId },
      table: { id: tableId },
      readOnly: false,
    },
  })
}

describe('Premium Row Comments Component Tests', () => {
  let testApp = null
  let mockServer = null

  beforeEach(() => {
    testApp = new PremiumTestApp()
    mockServer = new MockPremiumServer(testApp.mock)
  })

  afterEach(() => testApp.afterEach())

  test('User without premium features cannot write comments', async () => {
    const tableId = 1
    const rowId = 2
    mockServer.thereAreComments([{ comment: 'test comment' }], tableId, rowId)
    const rowCommentSidebar = await openRowCommentSidebar(testApp, {
      rowId,
      tableId,
    })
    expect(rowCommentSidebar.text()).toContain('rowCommentSidebar.onlyPremium')
    expect(rowCommentSidebar.text()).not.toContain('test comment')
  })

  async function postPendingComment() {
    testApp.authenticate({ id: 1, first_name: 'Jane', preferences: {} })
    testApp.giveCurrentUserGlobalPremiumFeatures()
    await testApp.store.dispatch('workspace/forceCreate', { id: 30, users: [] })
    testApp.mock.onGet(/row_comments/).reply(200, { results: [], count: 0 })
    const region = await testApp.mount(LiveRegion)
    const wrapper = await testApp.mount(RowCommentsSidebar, {
      props: {
        database: { workspace: { id: 30 } },
        row: { id: 20 },
        table: { id: 10 },
        readOnly: false,
      },
      global: {
        mocks: { $hasPermission: () => true },
        stubs: {
          RowComment: true,
          RichTextEditor: {
            template: `<button @click="$emit('update:modelValue', 'Hello'); $emit('stop-edit')">Send</button>`,
          },
        },
      },
    })

    let confirm
    const response = new Promise((resolve) => {
      confirm = resolve
    })
    testApp.mock.onPost(/row_comments/).reply(() => response)
    const rowComment = {
      id: 12,
      table_id: 10,
      row_id: 20,
      message: 'Hello',
      first_name: 'Jane',
      created_on: '2026-01-01T00:00:00Z',
    }
    await wrapper.get('.row-comments__foot button').trigger('click')
    await flushPromises()
    expect(wrapper.find('row-comment-stub').exists()).toBe(true)
    expect(region.text()).toBe('')
    return {
      wrapper,
      region,
      confirm: () => confirm([200, rowComment]),
      rowComment,
    }
  }

  test('only a confirmed local comment is announced', async () => {
    const { region, confirm, rowComment } = await postPendingComment()
    confirm()
    await vi.waitFor(() =>
      expect(region.text()).toBe('rowCommentSidebar.added')
    )
    await testApp.store.dispatch('row_comments/forceCreate', { rowComment })
    await flushPromises()
    expect(region.text()).toBe('rowCommentSidebar.added')
  })

  test.each([false, true])(
    'a linked row closes before its comment is confirmed (replacement dialog: %s)',
    async (replaced) => {
      const announcer = testApp.nuxtApp.$announcer
      const parent = { status: '', alert: '' }
      const other = { status: '', alert: '' }
      const closeParent = announcer.register(
        parent,
        document.createElement('div')
      )
      const { wrapper, region, confirm } = await postPendingComment()
      wrapper.unmount()
      region.unmount()
      const closeOther = replaced
        ? announcer.register(other, document.createElement('div'))
        : null
      vi.useFakeTimers()
      try {
        confirm()
        await flushPromises()
        await vi.advanceTimersByTimeAsync(100)
        expect(parent.status).toBe(replaced ? '' : 'rowCommentSidebar.added')
        expect(other.status).toBe('')
      } finally {
        vi.useRealTimers()
        closeOther?.()
        closeParent()
      }
    }
  )

  test.skip('User with global premium features can see comments', async () => {
    // TODO: This test doesn't pass after latest dependency updates
    testApp.giveCurrentUserGlobalPremiumFeatures()
    const tableId = 1
    const rowId = 2
    mockServer.thereAreComments([{ comment: 'test comment' }], tableId, rowId)
    const rowCommentSidebar = await openRowCommentSidebar(testApp, {
      tableId,
      rowId,
    })
    await flushPromises()
    expect(rowCommentSidebar.text()).not.toContain(
      'rowCommentSidebar.onlyPremium'
    )
    expect(rowCommentSidebar.text()).toContain('test comment')
  })
})
