import { Editor } from '@tiptap/vue-3'

/**
 * The Vue editor, with plugins that register and unregister safely next to
 * collaboration.
 *
 * Adding or removing a plugin recreates the plugin views, and the collaboration
 * plugin's new view dispatches a re-render of the document straight away. The
 * Vue editor only updates its `state` after the view, so that dispatch applies
 * to the previous state and drops the plugin that was just added, such as a
 * bubble menu. Updating `state` first keeps the plugin.
 */
export class DocsEditor extends Editor {
  registerPlugin(plugin, handlePlugins) {
    const current = [...this.view.state.plugins]
    const plugins = handlePlugins
      ? handlePlugins(plugin, current)
      : [...current, plugin]
    return this.reconfigurePlugins(plugins)
  }

  unregisterPlugin(nameOrPluginKey) {
    if (this.isDestroyed) return
    const prefixes = []
      .concat(nameOrPluginKey)
      .map((key) => (typeof key === 'string' ? `${key}$` : key.key))
    const current = this.view.state.plugins
    const plugins = current.filter(
      (plugin) => !prefixes.some((prefix) => plugin.key.startsWith(prefix))
    )
    if (plugins.length === current.length) return
    return this.reconfigurePlugins(plugins)
  }

  reconfigurePlugins(plugins) {
    const state = this.view.state.reconfigure({ plugins })
    this.reactiveState.value = state
    this.view.updateState(state)
    return this.view.state
  }
}
