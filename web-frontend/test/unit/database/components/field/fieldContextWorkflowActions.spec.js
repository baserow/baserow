import { vi } from 'vitest'
import { TestApp } from '@baserow/test/helpers/testApp'
import UpdateFieldContext from '@baserow/modules/database/components/field/UpdateFieldContext'
import CreateFieldContext from '@baserow/modules/database/components/field/CreateFieldContext'
import InsertFieldContext from '@baserow/modules/database/components/field/InsertFieldContext'

/**
 * The field create/update response carries a `has_workflow_actions` computed
 * before `afterFieldSaved` runs, and the store commits it verbatim, so
 * every cell renders the wrong branch until a reload. These tests pin that the
 * contexts correct the flag after the actions are saved, in both directions.
 */
describe('field contexts keep has_workflow_actions in sync', () => {
  let testApp = null
  let client = null
  // What the stubbed field form reports the save response got wrong. `null`
  // stands for a field type with nothing to correct.
  let reportedValuesAfterSave = null
  // Set by a test to make the stubbed form's action save fail.
  let actionSaveError = null
  // The options each `afterFieldSaved` call was given.
  let afterFieldSavedOptions = []

  const table = { id: 1 }
  const view = { id: 1, type: 'grid' }
  const database = { id: 1, workspace: { id: 1 } }
  const allFieldsInTable = [{ id: 1, type: 'text', name: 'Name' }]

  // Only what the context does with the form's answer matters here. The
  // editor itself is covered by fieldButtonSubForm.spec.js.
  const FieldFormStub = {
    name: 'FieldForm',
    props: [
      'table',
      'view',
      'primary',
      'forcedType',
      'allFieldsInTable',
      'defaultValues',
      'database',
    ],
    methods: {
      async afterFieldSaved(fieldId, options) {
        afterFieldSavedOptions.push(options)
        if (actionSaveError !== null) {
          throw actionSaveError
        }
      },
      fieldValuesAfterSave() {
        return reportedValuesAfterSave
      },
      reset() {},
      handleErrorByForm() {
        return false
      },
      isDescriptionFieldNotEmpty() {
        return false
      },
    },
    template: '<div />',
  }

  const buttonField = (overrides = {}) => ({
    id: 7,
    table_id: 1,
    name: 'Go',
    type: 'button',
    label: 'Go',
    has_workflow_actions: false,
    primary: false,
    read_only: false,
    related_fields: [],
    ...overrides,
  })

  const contextOf = (wrapper) =>
    wrapper.vm.$refs.createFieldContext ?? wrapper.vm

  const mountContext = async (component, propsData) => {
    const wrapper = await testApp.mount(component, {
      propsData,
      global: { stubs: { FieldForm: FieldFormStub } },
    })
    const context = contextOf(wrapper)
    context.$refs.context.forceRender()
    await context.$nextTick()
    return wrapper
  }

  beforeEach(async () => {
    testApp = new TestApp()
    reportedValuesAfterSave = null
    actionSaveError = null
    afterFieldSavedOptions = []
    client = testApp.getApp().$client
    vi.spyOn(client, 'get').mockResolvedValue({ data: [] })
    vi.spyOn(client, 'post').mockResolvedValue({ data: {} })
    vi.spyOn(client, 'patch').mockResolvedValue({ data: {} })
    vi.spyOn(client, 'delete').mockResolvedValue({ data: {} })
  })

  afterEach(async () => {
    await testApp.afterEach()
    vi.restoreAllMocks()
  })

  test('an update saves the field and its actions under one undo group', async () => {
    // Undo works on the group, so a save that changed the label and an action
    // is taken back by one undo rather than one per request.
    const field = buttonField()
    await testApp.store.dispatch('field/forceSetFields', { fields: [field] })
    client.patch.mockResolvedValue({ data: buttonField() })

    const wrapper = await mountContext(UpdateFieldContext, {
      table,
      field,
      view,
      allFieldsInTable,
      database,
    })
    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })

    const patched = client.patch.mock.calls[0][2]
    expect(patched.headers.ClientUndoRedoActionGroupId).toBeTruthy()
    expect(afterFieldSavedOptions).toEqual([
      { undoRedoActionGroupId: patched.headers.ClientUndoRedoActionGroupId },
    ])
  })

  test('each update save gets an undo group of its own', async () => {
    const field = buttonField()
    await testApp.store.dispatch('field/forceSetFields', { fields: [field] })
    client.patch.mockResolvedValue({ data: buttonField() })

    const wrapper = await mountContext(UpdateFieldContext, {
      table,
      field,
      view,
      allFieldsInTable,
      database,
    })
    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Again' })

    const [first, second] = afterFieldSavedOptions
    expect(first.undoRedoActionGroupId).not.toBe(second.undoRedoActionGroupId)
  })

  test('a create saves the field and its actions under one undo group', async () => {
    client.post.mockResolvedValue({ data: buttonField() })

    const wrapper = await mountContext(CreateFieldContext, {
      table,
      view,
      allFieldsInTable,
      database,
    })
    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })

    const created = client.post.mock.calls[0][2]
    expect(afterFieldSavedOptions).toEqual([
      { undoRedoActionGroupId: created.headers.ClientUndoRedoActionGroupId },
    ])
  })

  test('a failed action save leaves the editor open on the edits', async () => {
    // Closing would drop whatever did not save, leaving only a toast. The
    // field itself did save, so its callback still has to run.
    const field = buttonField()
    await testApp.store.dispatch('field/forceSetFields', { fields: [field] })

    const wrapper = await mountContext(UpdateFieldContext, {
      table,
      field,
      view,
      allFieldsInTable,
      database,
    })
    client.patch.mockResolvedValue({ data: { ...field } })
    // Shaped like an API error, which is what `notifyIf` turns into a toast
    // rather than re-throwing.
    actionSaveError = { handler: { notifyIf: vi.fn() } }
    const hide = vi.spyOn(wrapper.vm, 'hide')

    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
    await wrapper.emitted('update')[0][0].callback()

    expect(hide).not.toHaveBeenCalled()
    expect(wrapper.emitted('updated')).toBeUndefined()
    expect(wrapper.vm.loading).toBe(false)
  })

  test('a save that works closes the editor', async () => {
    const field = buttonField()
    await testApp.store.dispatch('field/forceSetFields', { fields: [field] })

    const wrapper = await mountContext(UpdateFieldContext, {
      table,
      field,
      view,
      allFieldsInTable,
      database,
    })
    client.patch.mockResolvedValue({ data: { ...field } })
    const hide = vi.spyOn(wrapper.vm, 'hide')

    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
    await wrapper.emitted('update')[0][0].callback()

    expect(hide).toHaveBeenCalled()
    expect(wrapper.emitted('updated')).toHaveLength(1)
  })

  test('a first action flips the flag the update response left false', async () => {
    const field = buttonField()
    await testApp.store.dispatch('field/forceSetFields', { fields: [field] })

    const wrapper = await mountContext(UpdateFieldContext, {
      table,
      field,
      view,
      allFieldsInTable,
      database,
    })

    // The response was built before the action existed.
    client.patch.mockResolvedValue({
      data: { ...field, has_workflow_actions: false },
    })
    reportedValuesAfterSave = { has_workflow_actions: true }

    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
    await wrapper.emitted('update')[0][0].callback()

    expect(testApp.store.getters['field/get'](7).has_workflow_actions).toBe(
      true
    )
  })

  test('losing the last action clears the flag the update response left true', async () => {
    const field = buttonField({ has_workflow_actions: true })
    await testApp.store.dispatch('field/forceSetFields', { fields: [field] })

    const wrapper = await mountContext(UpdateFieldContext, {
      table,
      field,
      view,
      allFieldsInTable,
      database,
    })

    // The response still describes the action that the save then removed.
    client.patch.mockResolvedValue({
      data: { ...field, has_workflow_actions: true },
    })
    reportedValuesAfterSave = { has_workflow_actions: false }

    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
    await wrapper.emitted('update')[0][0].callback()

    expect(testApp.store.getters['field/get'](7).has_workflow_actions).toBe(
      false
    )
  })

  test('a field type without workflow actions is left alone', async () => {
    const field = {
      id: 8,
      table_id: 1,
      name: 'Name',
      type: 'text',
      primary: false,
      read_only: false,
      related_fields: [],
    }
    await testApp.store.dispatch('field/forceSetFields', { fields: [field] })

    const wrapper = await mountContext(UpdateFieldContext, {
      table,
      field,
      view,
      allFieldsInTable,
      database,
    })

    client.patch.mockResolvedValue({ data: { ...field } })
    reportedValuesAfterSave = null

    await wrapper.vm.submit({ name: 'Name', type: 'text' })
    await wrapper.emitted('update')[0][0].callback()

    expect(
      testApp.store.getters['field/get'](8).has_workflow_actions
    ).toBeUndefined()
  })

  test('a created button field is stored with the flag its actions imply', async () => {
    const wrapper = await mountContext(CreateFieldContext, {
      table,
      view,
      allFieldsInTable,
      database,
    })

    client.post.mockResolvedValue({
      data: buttonField({ has_workflow_actions: false }),
    })
    reportedValuesAfterSave = { has_workflow_actions: true }

    await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
    await wrapper.emitted('field-created')[0][0].callback()

    expect(testApp.store.getters['field/get'](7).has_workflow_actions).toBe(
      true
    )
  })

  /**
   * Creating the field and saving its actions are two calls, so the second can
   * fail on a field that exists. Closing on that would discard the whole
   * configuration the user just typed.
   */
  describe('a creation whose actions fail', () => {
    const createWithFailingActions = async () => {
      const wrapper = await mountContext(CreateFieldContext, {
        table,
        view,
        allFieldsInTable,
        database,
      })
      client.post.mockResolvedValue({ data: buttonField() })
      client.patch.mockResolvedValue({ data: buttonField() })
      // Shaped like an API error, which `notifyIf` turns into a toast rather
      // than re-throwing.
      actionSaveError = { handler: { notifyIf: vi.fn() } }

      await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
      await wrapper.emitted('field-created')[0][0].callback()
      return wrapper
    }

    test('keeps the editor open on the edits', async () => {
      const wrapper = await createWithFailingActions()

      expect(wrapper.vm.createdField.id).toBe(7)
      expect(wrapper.vm.loading).toBe(false)
      // Without this the form checks its name against the field it just made.
      expect(wrapper.vm.defaultValues.id).toBe(7)
      expect(wrapper.emitted('field-created-callback-done')).toBeUndefined()
      // The field itself did save, so the view still has to hear about it.
      expect(testApp.store.getters['field/get'](7)).toBeTruthy()
    })

    test('saves a retry against that field rather than a second one', async () => {
      const wrapper = await createWithFailingActions()
      const hide = vi.spyOn(wrapper.vm, 'hide')
      actionSaveError = null

      await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })
      // The parent refreshes its rows first, then runs the callback.
      await wrapper.emitted('field-created')[1][0].callback()

      expect(client.post).toHaveBeenCalledTimes(1)
      expect(client.patch).toHaveBeenCalledWith(
        '/database/fields/7/',
        expect.objectContaining({ name: 'Go', type: 'button' }),
        expect.anything()
      )
      expect(hide).toHaveBeenCalled()
      expect(wrapper.vm.createdField).toBe(null)
      expect(wrapper.emitted('field-created-callback-done')).toHaveLength(1)
    })

    test('reports the retried field as it stands afterwards', async () => {
      const wrapper = await createWithFailingActions()
      actionSaveError = null
      client.patch.mockResolvedValue({ data: buttonField({ name: 'Renamed' }) })

      await wrapper.vm.submit({ name: 'Renamed', type: 'button', label: 'Go' })
      await wrapper.emitted('field-created')[1][0].callback()

      const done = wrapper.emitted('field-created-callback-done')
      expect(done).toHaveLength(1)
      // The copy taken when the field was made still calls it "Go".
      expect(done[0][0].newField.name).toBe('Renamed')
    })

    test('the retry patch is part of the create group', async () => {
      // Undo works on the group, so a patch outside it leaves the create to be
      // undone on its own: the field is trashed and the patch has nothing left
      // to undo.
      const wrapper = await createWithFailingActions()
      const created = client.post.mock.calls[0][2]
      actionSaveError = null

      await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })

      const patched = client.patch.mock.calls[0][2]
      expect(created.headers.ClientUndoRedoActionGroupId).toBeTruthy()
      expect(patched?.headers?.ClientUndoRedoActionGroupId).toBe(
        created.headers.ClientUndoRedoActionGroupId
      )
      // The retried actions too, on the attempt that failed and on this one.
      expect(afterFieldSavedOptions).toEqual([
        { undoRedoActionGroupId: created.headers.ClientUndoRedoActionGroupId },
        { undoRedoActionGroupId: created.headers.ClientUndoRedoActionGroupId },
      ])
    })

    test('the retry lets the parent refresh its rows first', async () => {
      // The create path hands the parent a callback so the rows are refreshed
      // before the field is committed. A retry that changes the type needs the
      // same, or the rows are read against the wrong column.
      const wrapper = await createWithFailingActions()
      actionSaveError = null

      await wrapper.vm.submit({ name: 'Go', type: 'button', label: 'Go' })

      const created = wrapper.emitted('field-created')
      expect(created).toHaveLength(2)
      // Nothing is finished until the parent runs the callback.
      expect(wrapper.emitted('field-created-callback-done')).toBeUndefined()

      await created[1][0].callback()

      expect(wrapper.emitted('field-created-callback-done')).toHaveLength(1)
    })

    test('dismissing a retry in flight reports the field once', async () => {
      const wrapper = await createWithFailingActions()
      actionSaveError = null
      let releasePatch = null
      client.patch.mockReturnValue(
        new Promise((resolve) => {
          releasePatch = () => resolve({ data: buttonField() })
        })
      )

      const retrying = wrapper.vm.submit({
        name: 'Go',
        type: 'button',
        label: 'Go',
      })
      wrapper.vm.hide()
      releasePatch()
      await retrying
      const created = wrapper.emitted('field-created')
      await created[created.length - 1][0].callback()

      expect(wrapper.emitted('field-created-callback-done')).toHaveLength(1)
    })

    test('reports the field once the retry is abandoned', async () => {
      const wrapper = await createWithFailingActions()

      wrapper.vm.hide()

      const done = wrapper.emitted('field-created-callback-done')
      expect(done).toHaveLength(1)
      expect(done[0][0].newField.id).toBe(7)
      expect(wrapper.vm.createdField).toBe(null)
      expect(wrapper.vm.defaultValues.id).toBeUndefined()
    })

    test('dismissing a retry that then fails still reports the field', async () => {
      // `@hidden` fires while the retry runs and does not fire again. The
      // retry failing reports nothing either, so without the close being held
      // the field is never handed over and the context stays on it: the next
      // create would patch this field instead of making a new one.
      const wrapper = await createWithFailingActions()
      let releasePatch = null
      client.patch.mockReturnValue(
        new Promise((resolve) => {
          releasePatch = () => resolve({ data: buttonField() })
        })
      )

      const retrying = wrapper.vm.submit({
        name: 'Go',
        type: 'button',
        label: 'Go',
      })
      wrapper.vm.hide()
      releasePatch()
      await retrying
      const created = wrapper.emitted('field-created')
      await created[created.length - 1][0].callback()

      expect(wrapper.emitted('field-created-callback-done')).toHaveLength(1)
      expect(wrapper.vm.createdField).toBe(null)
      expect(wrapper.vm.defaultValues.id).toBeUndefined()
    })

    test('dismissing a create whose actions fail still reports the field', async () => {
      // The same window on the first attempt: the field is made, the actions
      // are not, and the close lands before the callback settles it.
      const wrapper = await mountContext(CreateFieldContext, {
        table,
        view,
        allFieldsInTable,
        database,
      })
      let releasePost = null
      client.post.mockReturnValue(
        new Promise((resolve) => {
          releasePost = () => resolve({ data: buttonField() })
        })
      )
      actionSaveError = { handler: { notifyIf: vi.fn() } }

      const creating = wrapper.vm.submit({
        name: 'Go',
        type: 'button',
        label: 'Go',
      })
      wrapper.vm.hide()
      releasePost()
      await creating
      await wrapper.emitted('field-created')[0][0].callback()

      expect(wrapper.emitted('field-created-callback-done')).toHaveLength(1)
      expect(wrapper.vm.createdField).toBe(null)
      expect(wrapper.vm.defaultValues.id).toBeUndefined()
    })
  })

  describe('a save that finishes after the person left the table', () => {
    let refreshed = null
    let refreshEvent = null
    const refreshTable = (event) => {
      refreshEvent = event
      refreshed = event.callback()
    }

    beforeEach(() => {
      refreshed = null
      refreshEvent = null
      testApp.getApp().$bus.$on('table-refresh', refreshTable)
    })

    afterEach(() => testApp.getApp().$bus.$off('table-refresh', refreshTable))

    const openTable = (openView) => {
      const selected = { ...table, _: { selected: false } }
      testApp.store.commit('table/SET_SELECTED', {
        database: { tables: [selected] },
        table: selected,
      })
      testApp.store.commit('view/SET_SELECTED', { ...openView, _: {} })
    }

    const openOtherTable = async () => {
      const otherTable = { id: 2, _: { selected: false } }
      testApp.store.commit('table/SET_SELECTED', {
        database: { tables: [otherTable] },
        table: otherTable,
      })
      const otherField = buttonField({ id: 20, table_id: 2, name: 'Other' })
      client.get.mockResolvedValueOnce({ data: [otherField] })
      await testApp.store.dispatch('field/fetchAll', { table: otherTable })
    }

    const loadFieldsOfTable = async () => {
      client.get.mockResolvedValueOnce({ data: [] })
      await testApp.store.dispatch('field/fetchAll', { table })
    }

    const leaveDuringSave = async (
      component,
      request,
      response,
      props,
      whileAway = async () => {}
    ) => {
      const wrapper = await mountContext(component, {
        table,
        field: buttonField(),
        view,
        allFieldsInTable,
        database,
        ...props,
      })
      let release = null
      request.mockReturnValueOnce(new Promise((resolve) => (release = resolve)))
      const saving = contextOf(wrapper).submit({ ...response, type: 'button' })
      wrapper.unmount()
      await whileAway()
      release({ data: response })
      await saving
      await refreshed
      expect(afterFieldSavedOptions).toHaveLength(1)
    }

    test('an update reaches the fields of the table left', async () => {
      client.get.mockResolvedValueOnce({ data: [buttonField()] })
      await testApp.store.dispatch('field/fetchAll', { table })
      const renamed = buttonField({ name: 'Renamed' })

      await leaveDuringSave(UpdateFieldContext, client.patch, renamed)

      expect(testApp.store.getters['field/get'](7).name).toBe('Renamed')
    })

    test('an update leaves the fields of another table alone', async () => {
      await openOtherTable()

      await leaveDuringSave(
        UpdateFieldContext,
        client.patch,
        buttonField({ name: 'Renamed' })
      )

      expect(testApp.store.getters['field/getAll'].map((f) => f.name)).toEqual([
        'Other',
      ])
    })

    test('a create opened before another table leaves that table alone', async () => {
      const bus = testApp.getApp().$bus
      bus.$off('table-refresh', refreshTable)
      let queued = null
      bus.$on('table-refresh', ({ callback }) => (queued = callback))
      openTable({ id: 2, type: 'grid' })
      await loadFieldsOfTable()

      await leaveDuringSave(CreateFieldContext, client.post, buttonField(), {
        applyInitialFieldOptions: true,
      })
      await openOtherTable()
      await queued()

      expect(testApp.store.getters['field/getAll'].map((f) => f.name)).toEqual([
        'Other',
      ])
      expect(client.patch).toHaveBeenCalledWith(
        `/database/views/${view.id}/field-options/`,
        { field_options: { 7: { hidden: false } } },
        expect.anything()
      )
    })

    test('a create reaches the other view of the same table', async () => {
      openTable({ id: 2, type: 'grid' })
      await loadFieldsOfTable()
      testApp.store.commit('page/view/grid/SET_LAST_GRID_ID', 2)
      testApp.store.commit('page/view/grid/REPLACE_ALL_FIELD_OPTIONS', {
        1: { hidden: true },
      })

      await leaveDuringSave(CreateFieldContext, client.post, buttonField(), {
        applyInitialFieldOptions: true,
      })

      expect(testApp.store.getters['field/get'](7)).toBeDefined()
      const options = testApp.store.getters['page/view/grid/getAllFieldOptions']
      expect(options[7].hidden).toBe(true)
    })

    test('a create the table fetched again while saving shows once', async () => {
      openTable({ id: 2, type: 'grid' })

      await leaveDuringSave(
        CreateFieldContext,
        client.post,
        buttonField(),
        {},
        async () => {
          client.get.mockResolvedValueOnce({ data: [buttonField()] })
          await testApp.store.dispatch('field/fetchAll', { table })
        }
      )

      expect(testApp.store.getters['field/getAll'].map((f) => f.id)).toEqual([
        7,
      ])
      expect(refreshEvent.newField).toBeUndefined()
    })

    test('a create shows on the cards once its card is closed', async () => {
      const gallery = { id: 3, type: 'gallery' }
      openTable(gallery)
      await loadFieldsOfTable()

      await leaveDuringSave(CreateFieldContext, client.post, buttonField(), {
        view: gallery,
        applyInitialFieldOptions: true,
      })

      const options =
        testApp.store.getters['page/view/gallery/getAllFieldOptions']
      expect(options[7].hidden).toBe(false)
    })

    test('a create from insert left or right shows on the view it was made in', async () => {
      openTable(view)
      await loadFieldsOfTable()
      testApp.store.commit('page/view/grid/SET_LAST_GRID_ID', 99)

      await leaveDuringSave(InsertFieldContext, client.post, buttonField(), {
        fromField: allFieldsInTable[0],
      })

      const created = client.post.mock.calls[0][2]
      expect(client.patch).toHaveBeenCalledOnce()
      expect(client.patch).toHaveBeenCalledWith(
        `/database/views/${view.id}/field-options/`,
        { field_options: { 7: { hidden: false } } },
        expect.objectContaining({ headers: created.headers })
      )
    })

    test('a create from a field picker keeps the view options it gets on the server', async () => {
      await leaveDuringSave(CreateFieldContext, client.post, buttonField())

      expect(client.patch).not.toHaveBeenCalled()
    })
  })
})
