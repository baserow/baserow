import { NodeTypes, parse } from '@vue/compiler-dom'
import { Document, Input } from 'postcss'
import postcssHtml from 'postcss-html'
import valueParser from 'postcss-value-parser'

// The arguments of v-bind() are JavaScript. CSS rules can otherwise change
// identifiers, function names and even variables named after CSS colours.
function mapBindings(root, replace) {
  function rewrite(text) {
    const value = valueParser(text)
    value.walk((node, index, nodes) => {
      if (node.type !== 'function') return

      // The parser reads "2*v-bind(x)" as a function named "2*v-bind".
      // With "v-bind (x)" it puts the name in a separate word instead.
      let name = node.value
      if (!name) {
        let prev = index - 1
        while (prev >= 0 && ['space', 'comment'].includes(nodes[prev].type)) {
          prev--
        }
        if (nodes[prev]?.type !== 'word') return
        name = nodes[prev].value
      }
      if (!/v-bind$/i.test(name)) return

      const expression = valueParser.stringify(node.nodes)
      node.nodes = [{ type: 'word', value: replace(expression) }]
      return false
    })
    return value.toString()
  }

  root.walkDecls((decl) => {
    if (!/v-bind/i.test(decl.value)) return
    // PostCSS uses the raw text (including comments) until a fix changes the value.
    const raw = decl.raws.value
    if (raw && raw.value === decl.value) {
      raw.value = rewrite(decl.value)
      raw.raw = rewrite(raw.raw)
      decl.value = raw.value
    } else {
      decl.value = rewrite(decl.value)
    }
  })
}

// Only Vue's top-level <style> blocks are stylesheets. In particular, Nuxt's
// <Head><Style> and inline style attributes belong to the template.
export default {
  parse(source, options) {
    const input = new Input(source, options)
    const bindings = new Map()
    const blocks = new Document({
      source: { input },
      raws: { source, bindings },
    })
    if (!source.includes('<style')) return blocks

    const { children } = parse(source, { parseMode: 'sfc' })
    let styles = ''
    for (const { tag, props, loc } of children) {
      if (tag !== 'style') continue

      // Vue treats attribute names as case-sensitive, even when ESLint
      // normalizes them. <style Scoped> would leak into the global bundle.
      if (
        !props.some(
          (p) => p.type === NodeTypes.ATTRIBUTE && p.name === 'scoped'
        )
      ) {
        throw input.error(
          'Vue style blocks require a lowercase scoped attribute.',
          loc.start.line,
          loc.start.column
        )
      }

      // Preserve line, column and byte order mark offsets for reports and fixes.
      styles += source
        .slice(styles.length, loc.start.offset)
        .replace(/[^\r\n]/g, ' ')
      styles += loc.source
    }

    const html = postcssHtml.parse(styles, options)
    blocks.nodes = html.nodes.filter(
      (root) => !root.source.inline && root.nodes.length > 0
    )
    for (const root of blocks.nodes) {
      mapBindings(root, (expression) => {
        // Keep surrounding CSS at its original column while Stylelint runs.
        const key = String(bindings.size).padStart(expression.length, '0')
        bindings.set(key, expression)
        return key
      })
    }
    return blocks
  },
  stringify(blocks, builder) {
    const { source, bindings } = blocks.raws
    let offset = 0
    for (const root of blocks.nodes) {
      builder(source.slice(offset, root.source.start.offset))
      const fixed = bindings.size ? root.clone() : root
      if (bindings.size) {
        mapBindings(fixed, (key) => {
          if (!bindings.has(key)) throw new Error('Cannot restore Vue binding')
          return bindings.get(key)
        })
      }
      postcssHtml.stringify(fixed, builder)
      offset = root.source.end.offset
    }
    builder(source.slice(offset))
  },
}
