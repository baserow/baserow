import { reactive } from 'vue'
import { DATA_SCOPES } from '@baserow/modules/builder/constants'
import { getFormInputRestriction } from '@baserow/modules/builder/utils/formInputScope'

describe('form input scope in the editor', () => {
  const element = (id, path = []) => ({
    id,
    page_id: 1,
    _: { elementNamespacePath: path },
  })
  const check = (context, input) =>
    getFormInputRestriction(useNuxtApp().$store, context, input)

  test.each([
    [[], undefined],
    [[10], undefined],
    [[10, 11], undefined],
    [[1], 1],
    [[10, 1], 1],
    [[10, 11, 12], 12],
  ])('matches whole ancestor segments for %j', (path, targetId) => {
    const context = { page: { id: 1 }, element: element(2, [10, 11]) }
    expect(check(context, element(3, path))).toEqual(
      targetId === undefined ? undefined : { reason: 'inputRepeat', targetId }
    )
  })

  test('updates ordering after a move and excludes self and missing targets', () => {
    const target = element(2)
    const input = element(3)
    const page = reactive({ id: 1, orderedElements: [target, input] })
    const context = {
      page,
      element: target,
      dataScope: DATA_SCOPES.PRECEDING_FORM_DATA,
    }
    const later = { reason: 'inputOrder', targetId: target.id }
    expect(check(context, input)).toEqual(later)
    expect(check(context, target)).toEqual({ reason: 'inputSelf' })
    page.orderedElements.reverse()
    expect(check(context, input)).toBeUndefined()
    page.orderedElements.pop()
    expect(check(context, input)).toEqual(later)
  })

  test('excludes the target subtree for visibility but allows form submission', () => {
    const form = element(2)
    const input = element(3)
    const page = {
      id: 1,
      elementMap: { 2: form, 3: input },
      parentMap: { 3: 2 },
    }
    const context = {
      page,
      element: form,
      expressionLocation: 'visibility',
      dataScope: DATA_SCOPES.EXCLUDE_TARGET_SUBTREE,
    }
    expect(check(context, input)).toEqual({ reason: 'inputVisibility' })
    expect(check(context, element(4))).toBeUndefined()
    expect(check({ page, element: form }, input)).toBeUndefined()
  })

  test('distinguishes a shared owner from an input on the shared page', () => {
    const context = { page: { id: 1 }, element: element(2) }
    expect(check(context, { ...element(3), page_id: 2 })).toEqual({
      reason: 'sharedInput',
    })
    context.page.shared = true
    expect(check(context, element(3))).toEqual({ reason: 'inputShared' })
  })
})
