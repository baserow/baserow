import { computed, unref } from 'vue'
import { useNuxtApp } from '#app'
import RuntimeFormulaContext from '@baserow/modules/core/runtimeFormulaContext'
import { resolveFormula as coreResolveFormula } from '@baserow/modules/core/formula'

export function useResolveFormula({ applicationContext }) {
  const { $registry } = useNuxtApp()

  function getRuntimeFormulaContext(context) {
    return new Proxy(
      new RuntimeFormulaContext(
        $registry.getAll('builderDataProvider'),
        context
      ),
      {
        get(target, prop) {
          return target.get(prop)
        },
      }
    )
  }

  const runtimeFormulaContext = computed(() =>
    getRuntimeFormulaContext(unref(applicationContext))
  )

  const formulaFunctions = {
    get(name) {
      return $registry.get('runtimeFormulaFunction', name)
    },
  }

  function resolveFormula(formula, formulaContext = null, defaultIfError = '') {
    try {
      const context =
        typeof formulaContext === 'function'
          ? getRuntimeFormulaContext(formulaContext(unref(applicationContext)))
          : formulaContext || runtimeFormulaContext.value
      return coreResolveFormula(formula, formulaFunctions, context)
    } catch {
      return defaultIfError
    }
  }

  return { resolveFormula }
}
