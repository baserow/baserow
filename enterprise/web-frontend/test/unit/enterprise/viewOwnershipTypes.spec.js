import { expect, test } from 'vitest'

import { GridViewType } from '@baserow/modules/database/viewTypes'
import { KanbanViewType } from '@baserow_premium/viewTypes'
import { RestrictedViewOwnershipType } from '@baserow_enterprise/viewOwnershipTypes'

const viewTypes = { grid: GridViewType, kanban: KanbanViewType }

test.each([
  [{ type: 'grid' }, false, ['Name', 'Team']],
  [{ type: 'grid' }, true, ['Name', 'Salary', 'Team', 'Status']],
  [
    { type: 'kanban', single_select_field: 4 },
    false,
    ['Name', 'Team', 'Status'],
  ],
])(
  'restricted view %o ad hoc fields when the user can change field visibility: %s',
  (view, canUpdateFieldOptions, expected) => {
    const app = {
      $hasPermission: (operation) =>
        canUpdateFieldOptions &&
        operation === 'database.table.view.update_field_options',
      $store: {
        getters: {
          [`view/${view.type}/getAllFieldOptions`]: {
            1: { hidden: false },
            2: { hidden: true },
            3: { hidden: false },
            4: { hidden: true },
          },
        },
      },
    }
    app.$registry = { get: (_, type) => new viewTypes[type]({ app }) }
    const fields = [
      { id: 1, name: 'Name' },
      { id: 2, name: 'Salary' },
      { id: 3, name: 'Team' },
      { id: 4, name: 'Status' },
    ]

    const adhocFields = new RestrictedViewOwnershipType({ app }).getAdhocFields(
      view,
      fields,
      { workspace: { id: 1 } },
      ''
    )

    expect(adhocFields.map((field) => field.name)).toEqual(expected)
  }
)
