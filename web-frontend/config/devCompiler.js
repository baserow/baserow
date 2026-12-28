import {
  compileScript,
  compileStyleAsync,
  compileTemplate,
  invalidateTypeCache,
  parse,
  rewriteDefault,
  version,
} from 'vue/compiler-sfc'

const withoutSourceMap = (options) => ({ ...options, sourceMap: false })

// HMR only compares script trees to detect edits, so the source can stand in for them.
const comparableTree = (block) => (block ? [block.content] : undefined)

// @vitejs/plugin-vue always requests source maps in dev and has no option for it.
export const devCompiler = {
  version,
  rewriteDefault,
  invalidateTypeCache,
  compileStyleAsync,
  parse: (source, options) => {
    const result = parse(source, withoutSourceMap(options))
    const { template, scriptSetup } = result.descriptor
    // Only a TypeScript setup script reads the tree; templates parse again.
    if (template && !scriptSetup?.lang?.startsWith('ts')) {
      template.ast = undefined
    }
    return result
  },
  compileScript: (sfc, options) => {
    const script = compileScript(sfc, withoutSourceMap(options))
    script.scriptAst = comparableTree(sfc.script)
    script.scriptSetupAst = comparableTree(sfc.scriptSetup)
    return script
  },
  compileTemplate: (options) =>
    compileTemplate({
      ...options,
      compilerOptions: withoutSourceMap(options.compilerOptions),
    }),
}
