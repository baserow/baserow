/**
 * Writes with the older copy command, for browsers without the clipboard API or pages
 * where it is refused.
 * Values should be an object with mime types as key and clipboard content for this type
 * as value. This allow add the same data with multiple representation to the clipboard.
 * We can have a row saved as tsv string or as json string. Values must be strings.
 * @param {object} values object of mime types -> clipboard content.
 * @returns {boolean} Whether the values reached the clipboard.
 */
export const setRichClipboard = (values) => {
  let valuesSet = false
  const listener = (e) => {
    e.preventDefault()
    e.stopPropagation()
    Object.entries(values).forEach(([type, content]) => {
      e.clipboardData.setData(type, content)
    })
    valuesSet = true
  }
  document.addEventListener('copy', listener)
  try {
    return document.execCommand('copy') && valuesSet
  } finally {
    document.removeEventListener('copy', listener)
  }
}

/**
 * Copies the given text to the browser clipboard, with the older copy command when
 * the clipboard API is missing or refused.
 * @param {string} text
 * @returns {Promise<void>} Rejects when the text couldn't be copied. Throws straight
 * away instead when the clipboard API is missing and the copy command fails.
 */
export const copyToClipboard = (text) => {
  const copyWithCommand = (error) => {
    if (!setRichClipboard({ 'text/plain': text })) {
      throw error
    }
  }
  if (!navigator.clipboard) {
    copyWithCommand(new Error('The clipboard API is not available.'))
    return Promise.resolve()
  }
  return navigator.clipboard.writeText(text).catch(copyWithCommand)
}
