import { BaseSearchType } from '@baserow/modules/core/search/types/base'

// Splits `text` into parts, marking each match of `term` so it's highlighted.
function highlight(text, term) {
  if (!text) return []
  const lower = text.toLowerCase()
  const needle = (term || '').toLowerCase()
  const segments = []
  let start = 0
  let index = needle ? lower.indexOf(needle) : -1
  while (index !== -1) {
    if (index > start) {
      segments.push({ text: text.slice(start, index), highlighted: false })
    }
    segments.push({
      text: text.slice(index, index + needle.length),
      highlighted: true,
    })
    start = index + needle.length
    index = lower.indexOf(needle, start)
  }
  if (start < text.length) {
    segments.push({ text: text.slice(start), highlighted: false })
  }
  return segments
}

export class DocsPageSearchType extends BaseSearchType {
  constructor(context = {}) {
    super(context)
    this.type = 'docs_page'
    this.name = 'Pages'
    this.icon = 'iconoir-page'
    this.priority = 3
  }

  _getApplicationId(result) {
    return result.metadata?.docs_id ?? null
  }

  formatResultDisplay(result, context = null) {
    let description = (result.description || '').replace(/\s+/g, ' ')
    // The text starts a little before the match, often mid-word.
    const firstSpace = description.indexOf(' ')
    if (result.metadata?.description_start > 1 && firstSpace !== -1) {
      description = `…${description.slice(firstSpace)}`
    }
    return {
      title: result.title || this.app.$i18n.t('docsPageEditor.untitled'),
      subtitle: result.subtitle,
      descriptionSegments: highlight(description, context?.searchTerm),
    }
  }

  buildUrl(result) {
    const { docs_id: docsId, page_id: pageId } = result.metadata || {}
    if (!docsId || !pageId) return null
    return { name: 'docs-page', params: { docsId, pageId } }
  }

  isNavigable(result) {
    return !!(result.metadata?.docs_id && result.metadata?.page_id)
  }
}
