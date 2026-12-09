import { getDataNodesFromDataProvider } from '@baserow/modules/core/utils/dataProviders'
import RuntimeFormulaContext from '@baserow/modules/core/runtimeFormulaContext'

/**
 * The data a form of the builder can read, for service forms that work with
 * data paths without a formula input, e.g. the values of a PostgreSQL query.
 * They get it as `formulaData` and never see the builder's providers or its
 * application context.
 *
 * @param {Object} app The app, with its `$registry`.
 * @param {Array<string>} providerNames The builder data providers allowed.
 * @param {Function} getApplicationContext Returns the current context.
 */
export const createFormulaData = (
  app,
  providerNames,
  getApplicationContext
) => {
  // Read when first used, so creating it never touches the registry. A provider
  // that isn't registered is left out, rather than breaking the form.
  let registered = null
  const getProviders = () => {
    registered ??= providerNames
      .filter((name) => app.$registry.exists('builderDataProvider', name))
      .map((name) => app.$registry.get('builderDataProvider', name))
    return registered
  }
  const providerOf = (path) => {
    const [type] = path.split('.')
    return getProviders().find((provider) => provider.type === type)
  }
  return {
    /** The data the explorer offers. */
    getNodes() {
      return getDataNodesFromDataProvider(
        getProviders(),
        getApplicationContext()
      )
    },
    /**
     * A path by the titles of its last two steps, like "Parameter › id", or by
     * its own parts when no provider reads it.
     */
    getPathLabel(path) {
      const parts = path.split('.')
      const provider = providerOf(path)
      const titles = provider
        ? parts.map((part, index) =>
            provider.getPathTitle(
              getApplicationContext(),
              parts.slice(0, index + 1)
            )
          )
        : parts
      return titles.slice(-2).join(' › ')
    },
    /** Where the editor takes the value of a path from, '' when unknown. */
    getValueSource(path) {
      return (
        providerOf(path)?.getEditorValueSource(getApplicationContext()) || ''
      )
    },
    /** The data the formulas read, to resolve them as the editor does. */
    getFormulaContext() {
      return new RuntimeFormulaContext(
        Object.fromEntries(
          getProviders().map((provider) => [provider.type, provider])
        ),
        getApplicationContext()
      )
    },
  }
}
