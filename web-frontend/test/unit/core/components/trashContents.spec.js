import { shallowMount } from '@vue/test-utils'
import TrashContents from '@baserow/modules/core/components/trash/TrashContents'

describe('TrashContents', () => {
  const workspace = { id: 1, name: 'Workspace', trashed: false }
  const application = { id: 10, name: 'Database', trashed: false }

  const mountContents = ({
    storeWorkspace = { id: 1, _: { permissionsLoaded: true } },
    hasPermission = () => false,
    attachTo,
    props = {},
  } = {}) => {
    return shallowMount(TrashContents, {
      attachTo,
      props: {
        selectedTrashWorkspace: workspace,
        trashContents: [],
        loadingContents: false,
        loadingNextPage: false,
        totalServerSideTrashContentsCount: 1,
        ...props,
      },
      global: {
        stubs: {
          InfiniteScroll: { template: '<div><slot /></div>' },
          TrashEmptyModal: true,
          TrashEntry: false,
        },
        mocks: {
          $t: (key) => key,
          $filters: { nameAbbreviation: () => 'A' },
          $config: { public: { hoursUntilTrashPermanentlyDeleted: 72 } },
          $store: {
            getters: { 'workspace/get': () => storeWorkspace },
          },
          $hasPermission: hasPermission,
          $registry: {
            get: (registry, type) => ({
              getTrashItemTypeName: () => `trashType.${type}`,
            }),
          },
        },
      },
    })
  }

  it('moves focus only for the restored entry, falling back to the heading', async () => {
    const entries = [1, 2].map((id) => ({
      id,
      trash_item_type: 'field',
      name: `Field ${id}`,
    }))
    const wrapper = mountContents({
      attachTo: document.body,
      props: { trashContents: entries, totalServerSideTrashContentsCount: 2 },
    })
    try {
      const [first, second] = wrapper.findAll('button.trash-entry__action')
      first.element.focus()
      wrapper.vm.focusAfterRestore(entries[1])
      expect(document.activeElement).toBe(first.element)
      wrapper.vm.focusAfterRestore(entries[0])
      expect(document.activeElement).toBe(second.element)
      await wrapper.setProps({ trashContents: [entries[1]] })
      wrapper.vm.focusAfterRestore(entries[1])
      expect(document.activeElement).toBe(wrapper.get('h2').element)
    } finally {
      wrapper.unmount()
    }
  })

  it('hides the workspace empty button without workspace.empty_trash', () => {
    const hasPermission = vi.fn(() => false)
    const wrapper = mountContents({ hasPermission })

    expect(wrapper.vm.canEmpty).toBe(false)
    expect(hasPermission).toHaveBeenCalledWith(
      'workspace.empty_trash',
      expect.objectContaining({ id: 1 }),
      1
    )
  })

  it('shows the workspace empty button with workspace.empty_trash', () => {
    const wrapper = mountContents({ hasPermission: () => true })

    expect(wrapper.vm.canEmpty).toBe(true)
  })

  it('shows the empty button when the workspace permissions are unknown', () => {
    const hasPermission = vi.fn(() => false)
    const wrapper = mountContents({ storeWorkspace: null, hasPermission })

    expect(wrapper.vm.canEmpty).toBe(true)
    expect(hasPermission).not.toHaveBeenCalled()
  })

  it('keeps the application empty button for members', () => {
    const wrapper = mountContents({
      props: { selectedTrashApplication: application },
    })

    expect(wrapper.vm.canEmpty).toBe(true)
  })

  it('names application entries after the type of the application', () => {
    const wrapper = mountContents({
      props: {
        selectedTrashWorkspace: {
          ...workspace,
          applications: [{ id: 20, type: 'automation', trashed: true }],
        },
      },
    })

    expect(
      wrapper.vm.getTrashItemTypeName({
        trash_item_type: 'application',
        trash_item_id: 20,
      })
    ).toBe('trashType.automation')
    expect(
      wrapper.vm.getTrashItemTypeName({
        trash_item_type: 'table',
        trash_item_id: 20,
      })
    ).toBeNull()
  })
})
