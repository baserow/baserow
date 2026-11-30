import { reactive } from 'vue'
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
