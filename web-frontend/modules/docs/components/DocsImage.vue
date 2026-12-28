<template>
  <NodeViewWrapper
    class="docs-image"
    :class="{ 'docs-image--selected': selected }"
    contenteditable="false"
  >
    <div v-if="uploading" class="docs-image__empty">
      <div class="loading docs-image__loading"></div>
      {{ $t('docsImage.uploading') }}
    </div>
    <div v-else-if="!node.attrs.src" class="docs-image__empty">
      <div class="docs-image__empty-title">
        <i class="iconoir-media-image" aria-hidden="true"></i>
        {{ $t('docsImage.add') }}
      </div>
      <form
        v-if="editable"
        class="docs-image__picker"
        @submit.prevent="upload({ url: url.trim() })"
      >
        <Button
          type="secondary"
          icon="iconoir-upload"
          native-type="button"
          @click="fileInput.click()"
        >
          {{ $t('docsImage.upload') }}
        </Button>
        <input
          ref="fileInput"
          type="file"
          accept="image/*"
          class="docs-image__file"
          @change="onFile"
        />
        <span class="docs-image__or">{{ $t('docsImage.or') }}</span>
        <input
          v-model="url"
          type="url"
          class="docs-image__url"
          :placeholder="$t('docsImage.urlPlaceholder')"
          :aria-label="$t('docsImage.urlPlaceholder')"
        />
        <Button type="secondary" native-type="submit" :disabled="!url.trim()">
          {{ $t('docsImage.embed') }}
        </Button>
      </form>
    </div>
    <figure v-else class="docs-image__figure">
      <div
        ref="frame"
        class="docs-image__frame"
        :style="{ width: width ? `${width}%` : null }"
      >
        <img
          class="docs-image__img"
          :src="safeSrc"
          :alt="node.attrs.alt || ''"
          draggable="false"
        />
        <div v-if="editable" class="docs-image__widths">
          <button
            v-for="option in IMAGE_WIDTHS"
            :key="option"
            type="button"
            class="docs-image__width"
            :class="{ 'docs-image__width--active': width === option }"
            @click="updateAttributes({ width: option })"
          >
            {{ option }}%
          </button>
        </div>
        <span
          v-if="editable"
          class="docs-image__resize"
          :title="$t('docsImage.resize')"
          @pointerdown.prevent="startResize"
        ></span>
      </div>
      <figcaption
        v-if="editable && (node.attrs.caption || selected)"
        class="docs-image__caption"
      >
        <input
          class="docs-image__caption-input"
          :value="node.attrs.caption"
          :placeholder="$t('docsImage.captionPlaceholder')"
          :aria-label="$t('docsImage.captionPlaceholder')"
          @input="updateAttributes({ caption: $event.target.value })"
          @keydown.enter.prevent="$event.target.blur()"
        />
      </figcaption>
      <figcaption v-else-if="node.attrs.caption" class="docs-image__caption">
        {{ node.attrs.caption }}
      </figcaption>
    </figure>
  </NodeViewWrapper>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'
import { NodeViewWrapper, nodeViewProps } from '@tiptap/vue-3'
import { useNuxtApp } from '#imports'

import Button from '@baserow/modules/core/components/Button'
import {
  IMAGE_WIDTHS,
  pendingUploads,
  uploadImage,
} from '@baserow/modules/docs/editor/docsImage'
import {
  focusAfterBlock,
  hasLostFocus,
  useEditable,
} from '@baserow/modules/docs/utils/blocks'

const props = defineProps(nodeViewProps)

const { $client, $store, $i18n } = useNuxtApp()
const url = ref('')
const fileInput = ref(null)
const frame = ref(null)
const uploadingHere = ref(false)
// The width while it's dragged, so only the end of a drag is saved.
const dragWidth = ref(null)

const editable = useEditable(props.editor)
const uploading = computed(
  () => uploadingHere.value || pendingUploads.has(props.node.attrs.uploadId)
)
const width = computed(() => dragWidth.value ?? props.node.attrs.width)
// The URL comes from the shared page, so only web URLs are loaded.
const safeSrc = computed(() => {
  const src =
    props.extension.options.getImageUrl?.(props.node.attrs.userFileName) ??
    props.node.attrs.src
  return /^https?:\/\//i.test(src) ? src : null
})

async function upload(source) {
  if (!source.file && !source.url) return
  uploadingHere.value = true
  const attrs = await uploadImage(
    { client: $client, store: $store, i18n: $i18n },
    source
  )
  uploadingHere.value = false
  if (attrs) {
    url.value = ''
    props.updateAttributes(attrs)
    // The button or URL box that had the focus is gone.
    await nextTick()
    const pos = props.editor.isDestroyed ? null : props.getPos()
    if (hasLostFocus() && Number.isInteger(pos)) {
      focusAfterBlock(props.editor, pos)
    }
  }
}

function onFile(event) {
  const [file] = event.target.files
  event.target.value = ''
  if (file) upload({ file })
}

// Dragging the handle sets the width in percent of the page, like Notion. The
// image stays centred, so it grows on both sides of the middle.
function startResize(event) {
  const container = frame.value.parentElement.getBoundingClientRect()
  const middle = container.left + container.width / 2
  const move = (moveEvent) => {
    const percent = ((2 * (moveEvent.clientX - middle)) / container.width) * 100
    dragWidth.value = Math.round(Math.min(100, Math.max(10, percent)))
  }
  const end = () => {
    window.removeEventListener('pointermove', move)
    window.removeEventListener('pointerup', end)
    if (dragWidth.value !== null) {
      props.updateAttributes({ width: dragWidth.value })
    }
    dragWidth.value = null
  }
  move(event)
  window.addEventListener('pointermove', move)
  window.addEventListener('pointerup', end)
}
</script>
