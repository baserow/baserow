<template>
  <template v-if="isClientReady">
    <div v-if="hasChartData" ref="chartContainer" class="chart__container">
      <component
        :is="chartComponent"
        id="chart-id"
        :key="chartThemeKey"
        ref="chart"
        :options="chartOptions"
        :data="data"
        class="chart"
      />
    </div>

    <div v-else class="chart__no-data">
      <span class="chart__no-data-dashed-line"></span>
      <span class="chart__no-data-dashed-line"></span>
      <span class="chart__no-data-dashed-line"></span>
      <span class="chart__no-data-dashed-line"></span>
      <span class="chart__no-data-dashed-line"></span>
      <span class="chart__no-data-plain-line"></span>
    </div>
  </template>
</template>

<script>
import { Bar, Pie } from 'vue-chartjs'
import {
  Chart as ChartJS,
  ArcElement,
  LineElement,
  BarElement,
  PointElement,
  BarController,
  DoughnutController,
  LineController,
  PieController,
  CategoryScale,
  LinearScale,
  Legend,
  Title,
  Tooltip,
} from 'chart.js'
import { convertChartJsType } from '@baserow_premium/utils/chart'
import { followThemeInCharts } from '@baserow/modules/core/chartTheme'

// Only register what the bar, line, pie and doughnut series need, so that the
// unused chart.js controllers, scales and plugins can be tree-shaken.
ChartJS.register(
  ArcElement,
  LineElement,
  BarElement,
  PointElement,
  BarController,
  DoughnutController,
  LineController,
  PieController,
  CategoryScale,
  LinearScale,
  Legend,
  Title,
  Tooltip
)

export default {
  name: 'Chart',
  components: { Bar, Pie },
  props: {
    data: {
      type: Object,
      required: false,
      default: () => ({ datasets: [] }),
    },
    options: {
      type: Object,
      required: false,
      default: null,
    },
  },
  emits: ['rendered'],
  data() {
    return {
      isClientReady: false,
      chartResizeObserver: null,
      observedChartContainer: null,
      chartSize: null,
      chartThemeKey: 0,
    }
  },
  computed: {
    chartComponent() {
      const firstDatasetType = convertChartJsType(this.data.datasets?.[0]?.type)
      return ['pie', 'doughnut'].includes(firstDatasetType) ? 'Pie' : 'Bar'
    },
    hasChartData() {
      return this.data.datasets.length > 0
    },
    chartOptions() {
      const options = {
        responsive: false,
        maintainAspectRatio: false,
        plugins: {
          legend: {
            display: true,
            align: 'start',
            position: 'bottom',
            labels: {
              usePointStyle: true,
              boxWidth: 14,
              pointStyle: 'circle',
              padding: 20,
              generateLabels: function (chart) {
                if (chart.config.type === 'bar') {
                  return Legend.defaults.labels.generateLabels(chart)
                } else {
                  const original =
                    ChartJS.overrides.pie.plugins.legend.labels.generateLabels
                  if (chart.data.datasets.length <= 1) {
                    return original.call(this, chart)
                  }
                  const originalLabels = original.call(this, chart)
                  const datasetColors = chart.data.datasets.map(function (e) {
                    return e.backgroundColor
                  })
                  let datasetIndex = 0
                  const newLabels = []
                  for (const dataset of chart.data.datasets) {
                    originalLabels.forEach((label) => {
                      const newLabel = JSON.parse(JSON.stringify(label))
                      if (label.text) {
                        newLabel.text = `${label.text} - ${dataset.label}`
                      } else {
                        newLabel.text = dataset.label
                      }
                      newLabel.fillStyle =
                        datasetColors[datasetIndex]?.[
                          label.index % datasetColors[datasetIndex].length
                        ] || label.fillStyle
                      newLabels.push(newLabel)
                    })
                    datasetIndex += 1
                  }
                  return newLabels
                }
              },
            },
          },
          tooltip: {
            backgroundColor: '#202128',
            padding: 10,
            bodyFont: {
              size: 12,
            },
            titleFont: {
              size: 12,
            },
          },
        },
        ...(this.chartComponent === 'Bar'
          ? {
              scales: {
                x: {
                  ticks: {
                    callback(value) {
                      const label = String(this.getLabelForValue(value))
                      const labelCount = Math.max(
                        this.chart.data.labels.length,
                        1
                      )
                      // Tick labels are measured before chartArea exists on mount.
                      const chartWidth =
                        this.chart.chartArea?.width ?? this.chart.width ?? 175
                      const availableWidth = chartWidth / labelCount
                      const maxCharacters = Math.max(
                        4,
                        Math.min(25, Math.floor(availableWidth / 7))
                      )
                      return label.length > maxCharacters
                        ? `${label.slice(0, maxCharacters - 1)}…`
                        : label
                    },
                  },
                },
              },
            }
          : {}),
        elements: {
          bar: {
            borderRadius: {
              topLeft: 4,
              topRight: 4,
              bottomLeft: 0,
              bottomRight: 0,
            },
            borderWidth: 1,
            borderColor: '#5190ef',
            backgroundColor: '#5190ef',
            hoverBackgroundColor: '#5190ef',
          },
        },
      }

      return this.mergeOptions(options, this.options)
    },
  },
  watch: {
    chartComponent() {
      this.$nextTick(() => this.resizeChart())
    },
    hasChartData() {
      this.$nextTick(() => this.observeChartContainer())
    },
  },
  created() {
    this.stopChartTheme = followThemeInCharts(() => this.chartThemeKey++)
  },
  mounted() {
    this.isClientReady = true
    this.emitRendered()
    this.$nextTick(() => this.observeChartContainer())
  },
  updated() {
    if (this.isClientReady) {
      this.emitRendered()
    }
  },
  beforeUnmount() {
    this.stopChartTheme()
    this.chartResizeObserver?.disconnect()
    // vue-chartjs retains this instance in nextTick callbacks. Its unmount
    // hook destroys the canvas before those callbacks run, so cancel further
    // updates on this retiring instance while leaving its normal cleanup intact.
    const chart = this.$refs.chart?.chart
    if (chart) chart.update = () => {}
  },
  methods: {
    observeChartContainer() {
      const chartContainer = this.$refs.chartContainer

      if (chartContainer === this.observedChartContainer) {
        return
      }

      this.chartResizeObserver?.disconnect()
      this.observedChartContainer = chartContainer || null

      if (!chartContainer || typeof ResizeObserver === 'undefined') {
        return
      }

      this.chartResizeObserver = new ResizeObserver(([entry]) => {
        const { width, height } = entry.contentRect
        this.chartSize = { width, height }
        this.resizeChart()
      })
      this.chartResizeObserver.observe(chartContainer)
    },
    resizeChart() {
      if (!this.chartSize) {
        return
      }

      const { width, height } = this.chartSize
      this.$refs.chart?.chart?.resize(width, height)
    },
    mergeOptions(base, override) {
      if (!override) {
        return base
      }

      return Object.entries(override).reduce(
        (result, [key, value]) => {
          if (
            value &&
            typeof value === 'object' &&
            !Array.isArray(value) &&
            result[key] &&
            typeof result[key] === 'object' &&
            !Array.isArray(result[key])
          ) {
            result[key] = this.mergeOptions(result[key], value)
          } else {
            result[key] = value
          }
          return result
        },
        { ...base }
      )
    },
    emitRendered() {
      this.$nextTick(() => {
        const emitRendered = () => this.$emit('rendered')
        if (typeof window !== 'undefined' && window.requestAnimationFrame) {
          window.requestAnimationFrame(emitRendered)
        } else {
          emitRendered()
        }
      })
    },
  },
}
</script>
