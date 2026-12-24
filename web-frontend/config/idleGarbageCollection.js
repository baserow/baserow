import { performance } from 'node:perf_hooks'
import { setFlagsFromString } from 'node:v8'
import { runInNewContext } from 'node:vm'

const CHECK_INTERVAL_MS = 30_000
const IDLE_EVENT_LOOP_UTILIZATION = 0.05
const started = Symbol.for('baserow.idleGarbageCollection')

// A CLI flag would be lost in the process Nuxt forks when it restarts.
function exposeGarbageCollector() {
  setFlagsFromString('--expose-gc')
  return runInNewContext('gc')
}

// Node only collects under allocation pressure, so an idle server keeps its peak memory.
export function collectGarbageWhenIdle(collect = exposeGarbageCollector()) {
  if (globalThis[started]) {
    return
  }
  globalThis[started] = true

  let previous = performance.eventLoopUtilization()
  let wasBusy = false
  setInterval(() => {
    const { utilization } = performance.eventLoopUtilization(previous)
    if (utilization > IDLE_EVENT_LOOP_UTILIZATION) {
      wasBusy = true
    } else if (wasBusy) {
      wasBusy = false
      collect()
    }
    previous = performance.eventLoopUtilization()
  }, CHECK_INTERVAL_MS).unref()
}
