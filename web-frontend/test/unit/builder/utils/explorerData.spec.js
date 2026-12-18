import { reactive } from 'vue'
import { vi } from 'vitest'
import {
  getExplorerActions,
  getPageSourceIndex,
} from '@baserow/modules/builder/utils/explorerData'

describe('data explorer indexes', () => {
  test('shares a page index until the sources move or are replaced', () => {
    const page = reactive({ dataSources: [{ id: 1 }, { id: 2 }] })
    const index = getPageSourceIndex(page)
    for (let i = 0; i < 30; i++) expect(getPageSourceIndex(page)).toBe(index)
    expect(index.get('2').order).toBe(1)
    page.dataSources.reverse()
    expect(getPageSourceIndex(page).get('2').order).toBe(0)
    page.dataSources = [{ id: 3 }]
    expect(getPageSourceIndex(page).has('2')).toBe(false)
  })

  test('only sorts once across field lookups and follows action order and event changes', () => {
    const sorted = vi.fn((page) =>
      page.workflowActions.slice().sort((a, b) => a.order - b.order)
    )
    const store = {
      getters: { 'builderWorkflowAction/getElementWorkflowActions': sorted },
    }
    const page = reactive({
      workflowActions: [
        { id: 1, order: 1, event: 'click' },
        { id: 2, order: 2, event: 'click' },
      ],
    })
    const context = {
      page,
      element: { id: 1 },
      workflowAction: page.workflowActions[1],
    }
    const previous = () => getExplorerActions(store, context).previous
    for (let i = 0; i < 30; i++) expect(previous().has('1')).toBe(true)
    expect(sorted).toHaveBeenCalledTimes(1)
    page.workflowActions[0].order = 3
    expect(previous().size).toBe(0)
    page.workflowActions[0].order = 1
    page.workflowActions[0].event = 'submit'
    expect(previous().size).toBe(0)
    page.workflowActions[1].event = 'submit'
    expect(previous().has('1')).toBe(true)
  })
})
