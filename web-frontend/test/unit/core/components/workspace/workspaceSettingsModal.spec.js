import { nextTick, reactive } from 'vue'
import { flushPromises } from '@vue/test-utils'

import { TestApp } from '@baserow/test/helpers/testApp'
import WorkspaceSettingsModal from '@baserow/modules/core/components/workspace/WorkspaceSettingsModal'
import { SettingsType } from '@baserow/modules/core/settingsTypes'

function settingsType(type, order, enabledFor) {
  return new (class extends SettingsType {
    static getType() {
      return type
    }

    getIconClass() {
      return 'iconoir-settings'
    }

    getName() {
      return type
    }

    getOrder() {
      return order
    }

    getComponent() {
      return { name: type, template: `<div class="page-${type}" />` }
    }

    isEnabled(forWorkspace) {
      return enabledFor(forWorkspace)
    }
  })()
}

// Like the real settings types, these pages are only enabled once the
// permissions of the workspace are loaded.
const enabledOncePermissionsLoaded = (forWorkspace) =>
  forWorkspace._.permissionsLoaded === true

describe('WorkspaceSettingsModal', () => {
  let testApp = null

  beforeEach(() => {
    testApp = new TestApp()
    const registry = testApp.getRegistry()
    for (const type of Object.keys(registry.getAll('workspaceSettings'))) {
      registry.unregister('workspaceSettings', type)
    }
  })

  afterEach(async () => {
    await testApp.afterEach()
  })

  const registerSettingsTypes = (...types) => {
    for (const type of types) {
      testApp.getRegistry().register('workspaceSettings', type)
    }
  }

  const navLinkNames = (wrapper) =>
    wrapper.findAll('.modal-sidebar__nav-link').map((link) => link.text())

  test('only lists and opens the pages enabled for the workspace', async () => {
    registerSettingsTypes(
      settingsType('hidden', 10, () => false),
      settingsType('own', 20, (forWorkspace) => forWorkspace?.id === 1)
    )
    const workspace = { id: 1, name: 'Acme', _: { roles: [] } }
    vi.spyOn(testApp.getStore(), 'dispatch').mockImplementation(async () => {})

    const wrapper = await testApp.mount(WorkspaceSettingsModal, {
      props: { workspace },
    })
    await wrapper.vm.show()
    await flushPromises()

    expect(navLinkNames(wrapper)).toEqual(['own'])
    expect(wrapper.vm.page).toBe('own')
  })

  describe('when the permissions are loaded after the modal opens', () => {
    let workspace = null

    beforeEach(() => {
      workspace = reactive({
        id: 1,
        name: 'Acme',
        _: { roles: [], permissionsLoaded: false, permissions: null },
      })
      vi.spyOn(testApp.getStore(), 'dispatch').mockImplementation(
        async (action) => {
          if (action === 'workspace/fetchPermissions') {
            workspace._.permissionsLoaded = true
          }
        }
      )
    })

    const mount = () =>
      testApp.mount(WorkspaceSettingsModal, { props: { workspace } })

    test('selects and renders the first page', async () => {
      registerSettingsTypes(
        settingsType('first', 10, enabledOncePermissionsLoaded),
        settingsType('second', 20, enabledOncePermissionsLoaded)
      )
      const wrapper = await mount()
      await wrapper.vm.show()
      await flushPromises()

      expect(navLinkNames(wrapper)).toEqual(['first', 'second'])
      expect(wrapper.vm.page).toBe('first')
      expect(wrapper.find('.page-first').exists()).toBe(true)
      expect(wrapper.find('.placeholder').exists()).toBe(false)
    })

    test('shows a spinner while the permissions are loading', async () => {
      registerSettingsTypes(
        settingsType('first', 10, enabledOncePermissionsLoaded)
      )
      let resolvePermissions = null
      testApp.getStore().dispatch.mockImplementation((action) => {
        if (action === 'workspace/fetchPermissions') {
          return new Promise((resolve) => {
            resolvePermissions = () => {
              workspace._.permissionsLoaded = true
              resolve()
            }
          })
        }
        return Promise.resolve()
      })
      const wrapper = await mount()
      wrapper.vm.show()
      await nextTick()

      expect(wrapper.find('.loading-absolute-center').exists()).toBe(true)
      expect(wrapper.find('.placeholder').exists()).toBe(false)
      expect(wrapper.find('.page-first').exists()).toBe(false)
      // The class gives the modal its minimum height, so it isn't short while
      // only the spinner is in it.
      expect(wrapper.find('.modal__wrapper').classes()).toContain(
        'workspace-settings-modal'
      )

      resolvePermissions()
      await flushPromises()

      expect(wrapper.find('.loading-absolute-center').exists()).toBe(false)
      expect(wrapper.find('.page-first').exists()).toBe(true)
    })

    test('shows a message when no page is available', async () => {
      registerSettingsTypes(settingsType('hidden', 10, () => false))
      const wrapper = await mount()
      await wrapper.vm.show()
      await flushPromises()

      expect(wrapper.find('.placeholder').exists()).toBe(true)
      expect(navLinkNames(wrapper)).toEqual([])
      expect(wrapper.vm.page).toBeUndefined()
    })

    test('closes and notifies when the permissions fail to load', async () => {
      registerSettingsTypes(
        settingsType('first', 10, enabledOncePermissionsLoaded)
      )
      const error = { handler: { notifyIf: vi.fn() } }
      testApp.getStore().dispatch.mockImplementation(async (action) => {
        if (action === 'workspace/fetchPermissions') {
          throw error
        }
      })
      const wrapper = await mount()
      await wrapper.vm.show()
      await flushPromises()

      expect(error.handler.notifyIf).toHaveBeenCalledWith('workspace')
      expect(
        wrapper.findComponent({ name: 'Modal' }).emitted('hidden')
      ).toBeTruthy()
      expect(wrapper.vm.loading).toBe(false)
    })

    test('stays open when the permissions of an earlier opening fail to load', async () => {
      registerSettingsTypes(
        settingsType('first', 10, enabledOncePermissionsLoaded)
      )
      const error = { handler: { notifyIf: vi.fn() } }
      const requests = []
      testApp.getStore().dispatch.mockImplementation((action) => {
        if (action === 'workspace/fetchPermissions') {
          return new Promise((resolve, reject) => {
            requests.push({
              resolve: () => {
                workspace._.permissionsLoaded = true
                resolve()
              },
              reject: () => reject(error),
            })
          })
        }
        return Promise.resolve()
      })
      // The root modal resets its `open` flag in a `setTimeout` when hidden.
      const hideTimeout = () => new Promise((resolve) => setTimeout(resolve))
      const wrapper = await mount()
      const modal = wrapper.findComponent({ name: 'Modal' })

      // Closed while the permissions are loading, and opened again.
      wrapper.vm.show()
      await nextTick()
      wrapper.vm.hide()
      await hideTimeout()
      wrapper.vm.show()
      await nextTick()
      expect(requests.length).toBe(2)

      requests[0].reject()
      await flushPromises()
      await hideTimeout()

      expect(error.handler.notifyIf).not.toHaveBeenCalled()
      expect(modal.vm.open).toBe(true)
      expect(wrapper.find('.loading-absolute-center').exists()).toBe(true)

      requests[1].resolve()
      await flushPromises()

      expect(modal.vm.open).toBe(true)
      expect(wrapper.find('.loading-absolute-center').exists()).toBe(false)
      expect(wrapper.find('.page-first').exists()).toBe(true)
    })

    test('selects and renders the requested page', async () => {
      registerSettingsTypes(
        settingsType('first', 10, enabledOncePermissionsLoaded),
        settingsType('second', 20, enabledOncePermissionsLoaded)
      )
      const wrapper = await mount()
      await wrapper.vm.show('second')
      await flushPromises()

      expect(wrapper.vm.page).toBe('second')
      expect(wrapper.find('.page-second').exists()).toBe(true)
      expect(wrapper.find('.page-first').exists()).toBe(false)
    })

    test('falls back to the first page if the requested one is never enabled', async () => {
      registerSettingsTypes(
        settingsType('hidden', 10, () => false),
        settingsType('own', 20, enabledOncePermissionsLoaded)
      )
      const wrapper = await mount()
      await wrapper.vm.show('hidden')
      await flushPromises()

      expect(wrapper.vm.page).toBe('own')
      expect(wrapper.find('.page-own').exists()).toBe(true)
    })

    test('switches the page when a sidebar link is clicked', async () => {
      registerSettingsTypes(
        settingsType('first', 10, enabledOncePermissionsLoaded),
        settingsType('second', 20, enabledOncePermissionsLoaded)
      )
      const wrapper = await mount()
      await wrapper.vm.show()
      await flushPromises()

      await wrapper.findAll('.modal-sidebar__nav-link')[1].trigger('click')

      expect(wrapper.vm.page).toBe('second')
      expect(wrapper.find('.page-second').exists()).toBe(true)
      expect(wrapper.find('.page-first').exists()).toBe(false)
    })
  })
})
