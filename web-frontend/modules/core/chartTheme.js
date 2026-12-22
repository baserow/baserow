import { Chart } from 'chart.js'
import {
  isDarkTheme,
  paletteColor,
  watchTheme,
} from '@baserow/modules/core/theme'

let lightDefaults = null

// Chart.js paints on a canvas with colours from its own defaults, which ignore
// the CSS palette. Light keeps those defaults; dark sets the text and the grid
// lines from the palette.
function applyTheme() {
  if (lightDefaults === null) {
    lightDefaults = {
      color: Chart.defaults.color,
      borderColor: Chart.defaults.borderColor,
    }
  }
  if (isDarkTheme()) {
    Chart.defaults.color = paletteColor('neutral-900')
    Chart.defaults.borderColor = paletteColor('neutral-300')
  } else {
    Chart.defaults.color = lightDefaults.color
    Chart.defaults.borderColor = lightDefaults.borderColor
  }
}

const listeners = new Set()
let watching = false

/**
 * Makes charts follow the theme. Call it before the chart is created, in
 * `created()`. A chart copies these colours when it is created, so on a theme
 * change `onChange` must create the chart again, for example by changing its
 * `key`. Returns a function that stops listening.
 */
export function followThemeInCharts(onChange) {
  if (typeof document === 'undefined') {
    return () => {}
  }
  applyTheme()
  if (!watching) {
    watching = true
    watchTheme(() => {
      applyTheme()
      listeners.forEach((listener) => listener())
    })
  }
  listeners.add(onChange)
  return () => listeners.delete(onChange)
}
