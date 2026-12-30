<template>
  <div
    class="card"
    :class="{ 'card--loading': loading }"
    @mousedown="$emit('mousedown', $event)"
    @mousemove="$emit('mousemove', $event)"
    @mouseenter="$emit('mouseenter', $event)"
    @contextmenu.prevent="$emit('row-context', { row, event: $event })"
    @keydown.tab="tabOut"
  >
    <button
      v-if="!loading"
      type="button"
      class="visually-hidden"
      @click="$emit('open', row)"
    >
      {{ openLabel }}
    </button>
    <component
      :is="dec.component"
      v-for="dec in firstCellDecorations"
      :key="dec.decoration.id"
      v-bind="dec.propsFn(row)"
    />
    <RecursiveWrapper
      :components="
        wrapperDecorations.map((comp) => ({
          ...comp,
          props: comp.propsFn(row),
        }))
      "
    >
      <div v-if="coverImageField !== null" class="card__cover">
        <i
          v-if="!coverImageUrl"
          class="card__cover-empty-image iconoir-media-image"
        ></i>
        <div
          v-if="coverImageUrl !== null"
          class="card__cover-image"
          :style="{
            'background-image': 'url(' + coverImageUrl + ')',
          }"
        ></div>
      </div>
      <div class="card__content">
        <div class="card__fields">
          <div v-for="field in fields" :key="field.id" class="card__field">
            <div class="card__field-name">{{ field.name }}</div>
            <div class="card__field-value">
              <component
                :is="getCardComponent(field)"
                v-if="!loading"
                :row="row"
                :field="field"
                :value="row['field_' + field.id]"
                :workspace-id="workspaceId"
              />
            </div>
          </div>
        </div>
      </div>
    </RecursiveWrapper>
  </div>
</template>

<script>
import RecursiveWrapper from '@baserow/modules/core/components/RecursiveWrapper'
import { getPrimaryOrFirstField } from '@baserow/modules/database/utils/field'

export default {
  name: 'RowCard',
  components: { RecursiveWrapper },
  props: {
    fields: {
      type: Array,
      required: true,
    },
    decorationsByPlace: {
      type: Object,
      required: false,
      default: () => undefined,
    },
    row: {
      type: Object,
      required: false,
      default: () => undefined,
    },
    workspaceId: {
      type: Number,
      required: true,
    },
    loading: {
      type: Boolean,
      required: false,
      default: false,
    },
    coverImageField: {
      required: false,
      default: null,
      validator: (prop) => typeof prop === 'object' || prop === null,
    },
  },
  emits: [
    'mousedown',
    'mouseenter',
    'mousemove',
    'open',
    'row-context',
    'tab-out',
  ],
  computed: {
    openLabel() {
      const field = getPrimaryOrFirstField(this.fields)
      const value = field && this.row[`field_${field.id}`]
      const name =
        value === undefined
          ? ''
          : this.$registry
              .get('field', field.type)
              .toHumanReadableString(field, value)
      return name
        ? this.$t('rowCard.open', { name })
        : this.$t('rowCard.openRow', { id: this.row.id })
    },
    coverImageUrl() {
      const field = this.coverImageField
      if (field === null) {
        return null
      }
      const fieldType = this.$registry.get('field', field.type)
      if (!fieldType.canRepresentFiles(field)) {
        return null
      }

      const value = this.row[`field_${field.id}`]

      if (!Array.isArray(value)) {
        // might be a single file
        return value?.is_image ? value.thumbnails.card_cover.url : null
      }

      const image = value.find((file) => file.is_image)

      if (image === undefined) {
        return null
      }

      return image.thumbnails.card_cover.url
    },
    firstCellDecorations() {
      return this.decorationsByPlace?.first_cell || []
    },
    wrapperDecorations() {
      return this.decorationsByPlace?.wrapper || []
    },
  },
  methods: {
    getTabStops() {
      return this.$el.querySelectorAll('a[href], button:not([disabled])')
    },
    /**
     * Emits `tab-out` when Tab leaves the card from its last tab stop, or Shift+Tab
     * from its first, so that the view can move the focus to the neighbouring row.
     */
    tabOut(event) {
      const stops = this.getTabStops()
      const edge = event.shiftKey ? stops[0] : stops[stops.length - 1]
      if (event.target === edge) {
        this.$emit('tab-out', { row: this.row, event })
      }
    },
    focus(last = false) {
      const stops = this.getTabStops()
      stops[last ? stops.length - 1 : 0].focus({ preventScroll: true })
    },
    getCardComponent(field) {
      return this.$registry.get('field', field.type).getCardComponent(field)
    },
  },
}
</script>
