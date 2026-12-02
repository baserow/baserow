import elementForm from '@baserow/modules/builder/mixins/elementForm'

/**
 * The General side panel gives form element forms their data providers and
 * data scope, so this mixin doesn't provide them.
 */
export default {
  inject: ['workspace', 'builder', 'currentPage', 'elementPage', 'mode'],
  mixins: [elementForm],
}
