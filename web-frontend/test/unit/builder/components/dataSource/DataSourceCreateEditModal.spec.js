import { defineComponent } from 'vue'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { flushPromises } from '@vue/test-utils'

import DataSourceCreateEditModal from '@baserow/modules/builder/components/dataSource/DataSourceCreateEditModal'
import { ELEMENT_EVENTS } from '@baserow/modules/builder/enums'

const ModalStub = defineComponent({
  name: 'Modal',
  emits: ['show', 'hidden'],
  methods: {
    hide() {
      this.$emit('hidden')
    },
  },
  template: '<div><slot /></div>',
})

const DataSourceFormStub = defineComponent({
  name: 'DataSourceForm',
  emits: ['saved', 'values-changed', 'submitted'],
  methods: { reset() {} },
  data: () => ({ v$: { $anyError: false } }),
  template: '<div class="data-source-form-stub" />',
})

const builder = { id: 1, workspace: { id: 1 } }
const currentPage = { id: 1 }
const sharedPage = { id: 2 }
const dataSource = { id: 3, page_id: 1, type: 'http_get', url: 'b' }
const elements = {
  1: [{ id: 10, page_id: 1 }],
  2: [{ id: 20, page_id: 2 }],
}

async function mountComponent(dispatch) {
  return await mountSuspended(DataSourceCreateEditModal, {
    props: { dataSourceId: dataSource.id },
    global: {
      provide: { builder, currentPage },
      stubs: {
        Modal: ModalStub,
        DataSourceForm: DataSourceFormStub,
        Error: true,
        Alert: true,
        Button: true,
        ButtonText: true,
      },
      mocks: {
        $store: {
          getters: {
            'dataSource/getPageDataSources': (page) =>
              page.id === currentPage.id ? [dataSource] : [],
            'page/getSharedPage': () => sharedPage,
            'page/getById': () => currentPage,
            'integration/getUsableIntegrations': () => [],
            'element/getElementsOrdered': (page) => elements[page.id],
          },
          dispatch,
        },
        $t: (key) => key,
      },
    },
  })
}

function callsOf(dispatch, action) {
  return dispatch.mock.calls.filter(([name]) => name === action)
}

describe('DataSourceCreateEditModal', () => {
  test('the elements fetch the data source again when the modal closes after a test saved it', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)
    const modal = wrapper.findComponent(ModalStub)

    modal.vm.$emit('show')
    wrapper.findComponent(DataSourceFormStub).vm.$emit('saved')
    await flushPromises()

    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(0)

    modal.vm.$emit('hidden')
    await flushPromises()

    expect(callsOf(dispatch, 'element/emitElementEvent')).toEqual([
      [
        'element/emitElementEvent',
        {
          event: ELEMENT_EVENTS.DATA_SOURCE_AFTER_UPDATE,
          elements: [...elements[1], ...elements[2]],
          dataSourceId: dataSource.id,
          builder,
        },
      ],
    ])

    modal.vm.$emit('hidden')
    await flushPromises()

    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(1)
  })

  test('closing without a test that saved does not refresh the elements', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)
    const modal = wrapper.findComponent(ModalStub)

    modal.vm.$emit('show')
    modal.vm.$emit('hidden')
    await flushPromises()

    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(0)
  })

  test('the page content refresh is held while the modal is open', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)
    const modal = wrapper.findComponent(ModalStub)

    modal.vm.$emit('show')
    await flushPromises()

    expect(
      callsOf(dispatch, 'dataSourceContent/holdPageDataSourceContentFetch')
    ).toEqual([
      [
        'dataSourceContent/holdPageDataSourceContentFetch',
        { page: currentPage },
      ],
      [
        'dataSourceContent/holdPageDataSourceContentFetch',
        { page: sharedPage },
      ],
    ])
    expect(
      callsOf(dispatch, 'dataSourceContent/releasePageDataSourceContentFetch')
    ).toHaveLength(0)

    modal.vm.$emit('hidden')
    await flushPromises()

    expect(
      callsOf(dispatch, 'dataSourceContent/releasePageDataSourceContentFetch')
    ).toEqual([
      [
        'dataSourceContent/releasePageDataSourceContentFetch',
        { page: currentPage },
      ],
      [
        'dataSourceContent/releasePageDataSourceContentFetch',
        { page: sharedPage },
      ],
    ])
  })

  test('the page content refresh is released when the modal unmounts without hiding', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)

    wrapper.findComponent(ModalStub).vm.$emit('show')
    await flushPromises()
    wrapper.unmount()

    expect(
      callsOf(dispatch, 'dataSourceContent/releasePageDataSourceContentFetch')
    ).toEqual([
      [
        'dataSourceContent/releasePageDataSourceContentFetch',
        { page: currentPage },
      ],
      [
        'dataSourceContent/releasePageDataSourceContentFetch',
        { page: sharedPage },
      ],
    ])
  })

  test('the elements fetch the data source again when the modal unmounts without hiding after a test saved it', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)

    wrapper.findComponent(ModalStub).vm.$emit('show')
    wrapper.findComponent(DataSourceFormStub).vm.$emit('saved')
    await flushPromises()

    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(0)

    wrapper.unmount()

    expect(callsOf(dispatch, 'element/emitElementEvent')).toEqual([
      [
        'element/emitElementEvent',
        {
          event: ELEMENT_EVENTS.DATA_SOURCE_AFTER_UPDATE,
          elements: [...elements[1], ...elements[2]],
          dataSourceId: dataSource.id,
          builder,
        },
      ],
    ])
  })

  test('Save after a test with nothing left to save only closes the modal', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)
    const modal = wrapper.findComponent(ModalStub)
    const form = wrapper.findComponent(DataSourceFormStub)

    modal.vm.$emit('show')
    form.vm.$emit('values-changed', { url: 'typed' })
    // The test saved the form, so the store holds what the form submits.
    form.vm.$emit('saved')
    form.vm.$emit('submitted', { url: 'b', type: 'http_get' })
    await flushPromises()

    expect(callsOf(dispatch, 'dataSource/update')).toHaveLength(0)
    expect(wrapper.emitted('updated')).toEqual([[dataSource]])
    expect(modal.emitted('hidden')).toHaveLength(1)
    // The refresh owed by the test, sent when the modal closed.
    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(1)
  })

  test('Save with nothing saved at all closes the modal without any request', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)
    const modal = wrapper.findComponent(ModalStub)
    const form = wrapper.findComponent(DataSourceFormStub)

    modal.vm.$emit('show')
    form.vm.$emit('values-changed', { url: 'typed' })
    form.vm.$emit('submitted', { url: 'b', type: 'http_get' })
    await flushPromises()

    expect(callsOf(dispatch, 'dataSource/update')).toHaveLength(0)
    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(0)
    expect(wrapper.emitted('updated')).toEqual([[dataSource]])
    expect(modal.emitted('hidden')).toHaveLength(1)
  })

  test('Save with a real change updates only the differences', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)
    const modal = wrapper.findComponent(ModalStub)
    const form = wrapper.findComponent(DataSourceFormStub)

    modal.vm.$emit('show')
    form.vm.$emit('submitted', { url: 'c', type: 'http_get' })
    await flushPromises()

    expect(callsOf(dispatch, 'dataSource/update')).toEqual([
      [
        'dataSource/update',
        {
          page: currentPage,
          dataSourceId: dataSource.id,
          values: { url: 'c' },
        },
      ],
    ])
    expect(modal.emitted('hidden')).toHaveLength(1)
    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(1)
  })

  test('Save with a further change after a test refreshes the elements once', async () => {
    const dispatch = vi.fn().mockResolvedValue({})
    const wrapper = await mountComponent(dispatch)
    const modal = wrapper.findComponent(ModalStub)
    const form = wrapper.findComponent(DataSourceFormStub)

    modal.vm.$emit('show')
    // The test saved the form, then the user changed it again before saving.
    form.vm.$emit('saved')
    form.vm.$emit('submitted', { url: 'c', type: 'http_get' })
    await flushPromises()

    expect(callsOf(dispatch, 'dataSource/update')).toHaveLength(1)
    expect(modal.emitted('hidden')).toHaveLength(1)
    // The save refreshed the elements, so the close must not do it again.
    expect(callsOf(dispatch, 'element/emitElementEvent')).toHaveLength(1)
  })
})
