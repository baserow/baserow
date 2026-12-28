import { Node, mergeAttributes } from '@tiptap/core'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { VueNodeViewRenderer } from '@tiptap/vue-3'
import { reactive } from 'vue'

import { uuid } from '@baserow/modules/core/utils/string'
import UserFileService from '@baserow/modules/core/services/userFile'
import {
  isImageUploadCandidate,
  isRenderableUserFile,
  sanitizeUploadFileName,
} from '@baserow/modules/core/editor/richTextImageUtils'
import { notifyIf } from '@baserow/modules/core/utils/error'
import DocsImage from '@baserow/modules/docs/components/DocsImage'
import { focusAfterInserted } from '@baserow/modules/docs/utils/blocks'

// The widths an image can have, in percent of the page width.
export const IMAGE_WIDTHS = [25, 50, 75, 100]

// The uploads this tab is running, by the `uploadId` of their image block.
// Other tabs see such a block as an empty image until the upload lands.
export const pendingUploads = reactive(new Set())

/**
 * Uploads an image to the user files and returns the block attributes for it.
 * Shows a toast and returns null when the upload fails or isn't an image.
 */
export async function uploadImage({ client, store, i18n }, { file, url }) {
  const service = UserFileService(client)
  try {
    const { data } = file
      ? await service.uploadFile(
          new File([file], sanitizeUploadFileName(file.name), {
            type: file.type,
          })
        )
      : await service.uploadViaURL(url)
    if (!isRenderableUserFile(data)) {
      store.dispatch('toast/error', {
        title: i18n.t('docsImage.notAnImageTitle'),
        message: i18n.t('docsImage.notAnImage', { name: data.original_name }),
      })
      return null
    }
    return {
      userFileName: data.name,
      src: data.url,
      alt: data.original_name.replace(/\.[^.]+$/, ''),
    }
  } catch (error) {
    notifyIf(error, 'userFile')
    return null
  }
}

/**
 * Inserts an image block per file at `pos` and fills each in once its file is
 * uploaded. A block whose upload fails is removed.
 */
function uploadFiles(editor, options, files, pos) {
  const ids = files.map(() => uuid())
  editor
    .chain()
    .insertContentAt(
      pos,
      ids.map((uploadId) => ({ type: 'docsImage', attrs: { uploadId } }))
    )
    .run()
  focusAfterInserted(editor)
  files.forEach(async (file, index) => {
    const uploadId = ids[index]
    pendingUploads.add(uploadId)
    const attrs = await uploadImage(options, { file })
    pendingUploads.delete(uploadId)
    if (editor.isDestroyed) return
    const { tr, doc } = editor.state
    doc.descendants((node, nodePos) => {
      if (node.type.name !== 'docsImage' || node.attrs.uploadId !== uploadId) {
        return true
      }
      if (attrs) {
        tr.setNodeMarkup(nodePos, null, {
          ...node.attrs,
          ...attrs,
          uploadId: null,
        })
      } else {
        tr.delete(nodePos, nodePos + node.nodeSize)
      }
      return false
    })
    if (tr.docChanged) editor.view.dispatch(tr)
  })
}

const imageFiles = (fileList) =>
  Array.from(fileList ?? []).filter(isImageUploadCandidate)

/**
 * An image block. It stores the user file name and URL of an uploaded image,
 * so exports can carry the file, its width in percent and an optional caption.
 * Pasted and dropped image files are uploaded into new image blocks.
 */
export const DocsImageNode = Node.create({
  name: 'docsImage',
  group: 'block',
  atom: true,
  draggable: true,

  addOptions() {
    // `getImageUrl` gives the current URL of an image file by its name, as the
    // page's content endpoint returns them. A stored `src` can expire, like a
    // signed S3 link, so it's only used for images without one.
    return { client: null, store: null, i18n: null, getImageUrl: null }
  },

  addAttributes() {
    return {
      userFileName: { default: null },
      src: { default: null },
      alt: { default: '' },
      // In percent of the page width, null for the image's own size.
      width: { default: null },
      caption: { default: '' },
      // Set while the file uploads, so the upload finds its block again.
      uploadId: { default: null },
    }
  },

  parseHTML() {
    return [{ tag: 'figure[data-docs-image]' }]
  },

  renderHTML({ node, HTMLAttributes }) {
    return [
      'figure',
      mergeAttributes(HTMLAttributes, { 'data-docs-image': '' }),
      ['img', { src: node.attrs.src, alt: node.attrs.alt }],
      ['figcaption', {}, node.attrs.caption || ''],
    ]
  },

  renderMarkdown(node) {
    const { src, alt, caption } = node.attrs ?? {}
    if (!src) return ''
    const escape = (text) => (text || '').replace(/[[\]\\]/g, '\\$&')
    // Only what would end the link early is escaped, so signed URLs stay valid.
    const url = src.replace(/[ ()]/g, (c) => `%${c.charCodeAt(0).toString(16)}`)
    const image = `![${escape(alt)}](${url})`
    return caption ? `${image}\n\n*${escape(caption)}*` : image
  },

  addNodeView() {
    return VueNodeViewRenderer(DocsImage, {
      // The caption and the upload controls take their own clicks and keys.
      stopEvent: ({ event }) =>
        !!event.target.closest?.('input, button, .docs-image__resize'),
    })
  },

  addProseMirrorPlugins() {
    const { editor, options } = this
    return [
      new Plugin({
        key: new PluginKey('docsImageUpload'),
        props: {
          handlePaste: (view, event) => {
            // Copying text from an office document also brings a picture of
            // it, so files only count when there's no text, like in core.
            if (event.clipboardData?.getData('text/plain').trim()) return false
            const files = imageFiles(event.clipboardData?.files)
            if (!files.length || !view.editable) return false
            uploadFiles(editor, options, files, view.state.selection.from)
            return true
          },
          handleDrop: (view, event) => {
            const files = imageFiles(event.dataTransfer?.files)
            if (!files.length || !view.editable) return false
            event.preventDefault()
            const at = view.posAtCoords({
              left: event.clientX,
              top: event.clientY,
            })
            uploadFiles(
              editor,
              options,
              files,
              at?.pos ?? view.state.selection.from
            )
            return true
          },
        },
      }),
    ]
  },
})
