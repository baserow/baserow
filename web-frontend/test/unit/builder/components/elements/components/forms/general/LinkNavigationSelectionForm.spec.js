import { mountSuspended } from '@nuxt/test-utils/runtime'
import LinkNavigationSelectionForm from '@baserow/modules/builder/components/elements/components/forms/general/LinkNavigationSelectionForm'

describe('LinkNavigationSelectionForm', () => {
  const pages = [
    {
      id: 2,
      name: 'Details',
      shared: false,
      order: 1,
      path: '/details',
      path_params: [],
      query_params: [],
    },
    {
      id: 3,
      name: 'Summary',
      shared: false,
      order: 2,
      path: '/summary',
      path_params: [],
      query_params: [],
    },
  ]

  const sharedPage = { id: 1, name: '__shared__', shared: true }

  const mountComponent = ({ props = {}, elementPage = pages[0] }) => {
    const builder = { id: 1, theme: {}, pages }
    const page = elementPage
    const workspace = { id: 1 }
    const mode = 'editing'
    return mountSuspended(LinkNavigationSelectionForm, {
      props,
      global: {
        provide: {
          workspace,
          builder,
          currentPage: page,
          elementPage,
          mode,
          applicationContext: { builder, page, mode, workspace },
        },
      },
    })
  }

  const selectedPageName = (wrapper) => {
    const el = wrapper.find(
      '.link-navigation-selection-form__navigate-option-page-name'
    )
    return el.exists() ? el.text() : null
  }

  test('shows the destination page from the default values', async () => {
    const wrapper = await mountComponent({
      props: {
        defaultValues: { navigation_type: 'page', navigate_to_page_id: 2 },
      },
    })
    expect(selectedPageName(wrapper)).toBe('Details')
  })

  // An undo/redo reaches the sidebar form as: the store updates, then the parent
  // re-applies the reverted/restored values through the form mixin's `reset()`.
  const applyUndoRedo = async (wrapper, defaultValues) => {
    await wrapper.setProps({ defaultValues })
    await wrapper.vm.reset()
    await wrapper.vm.$nextTick()
  }

  test('re-syncs the selected page when the action is reset (undo/redo)', async () => {
    const wrapper = await mountComponent({
      props: {
        defaultValues: { navigation_type: 'page', navigate_to_page_id: 2 },
      },
    })
    expect(selectedPageName(wrapper)).toBe('Details')

    // Undo clears the destination: the dropdown must no longer show a page.
    await applyUndoRedo(wrapper, {
      navigation_type: 'page',
      navigate_to_page_id: null,
    })
    expect(selectedPageName(wrapper)).toBe(null)

    // Redo restores a (different) destination: the dropdown must reflect it.
    await applyUndoRedo(wrapper, {
      navigation_type: 'page',
      navigate_to_page_id: 3,
    })
    expect(selectedPageName(wrapper)).toBe('Summary')
  })

  test('resetting on undo does not write navigate_to_url back to a blank string', async () => {
    // Regression: the dropdown selection used to be mirrored in local state, and
    // re-syncing it wrote `navigate_to_url` back to '' (a string) which differs
    // from the stored object form. On undo that emitted a spurious change, which
    // registered a new action and discarded the redo stack ("No more actions to
    // redo"). Deriving the selection means the reset must not mutate the url.
    const wrapper = await mountComponent({
      props: {
        defaultValues: {
          navigation_type: 'page',
          navigate_to_page_id: 2,
          navigate_to_url: {},
        },
      },
    })

    await applyUndoRedo(wrapper, {
      navigation_type: 'page',
      navigate_to_page_id: null,
      navigate_to_url: {},
    })

    const emissions = wrapper.emitted('values-changed') || []
    for (const [payload] of emissions) {
      expect(payload.navigate_to_url).not.toBe('')
    }
  })

  // A saved modal target keeps the option listed whatever the feature flag.
  const modalLinkTo = (pageId) => ({
    navigation_type: 'page',
    navigate_to_page_id: pageId,
    target: 'modal',
  })

  const modalButton = (wrapper) =>
    wrapper
      .findAll('.radio-group__radio-button')
      .find((button) =>
        button.text().includes('linkNavigationSelection.targetModal')
      )

  test('disables the modal target when linking to the element page', async () => {
    const wrapper = await mountComponent({
      props: { defaultValues: modalLinkTo(2) },
      elementPage: pages[0],
    })
    const button = modalButton(wrapper)
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.attributes('title')).toBe(
      'linkNavigationSelection.targetModalSamePage'
    )
    expect(wrapper.find('.control__helper-text').text()).toBe(
      'linkNavigationSelection.targetModalSamePage'
    )
    // The saved target isn't rewritten on mount.
    expect(wrapper.vm.values.target).toBe('modal')
    for (const [payload] of wrapper.emitted('values-changed') || []) {
      expect(payload.target).toBe('modal')
    }
  })

  test.each([
    ['another page', 3, pages[0]],
    ['the shared page of the element', 2, sharedPage],
  ])(
    'keeps the modal target enabled when linking to %s',
    async (_, pageId, elementPage) => {
      const wrapper = await mountComponent({
        props: { defaultValues: modalLinkTo(pageId) },
        elementPage,
      })
      const button = modalButton(wrapper)
      expect(button.attributes('disabled')).toBeUndefined()
      expect(button.attributes('title')).toBeFalsy()
      expect(wrapper.find('.control__helper-text').exists()).toBe(false)
    }
  )

  test('resets a modal target when the element page is selected', async () => {
    const wrapper = await mountComponent({
      props: { defaultValues: modalLinkTo(3) },
      elementPage: pages[0],
    })
    wrapper.vm.navigateTo = 2
    await wrapper.vm.$nextTick()
    expect(wrapper.vm.values.target).toBe('self')
  })
})
