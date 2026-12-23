import MarkdownIt from 'markdown-it'
import katex from 'katex'
import 'katex/dist/katex.min.css'

const md = new MarkdownIt({ html: false, linkify: false, breaks: true })
md.renderer.rules.image = (tokens, i) => md.utils.escapeHtml(tokens[i].content)
md.validateLink = (url) => /^https?:\/\/[^\s\\]+$/i.test(url)
md.renderer.rules.link_open = (tokens, i, options, _, self) => {
  tokens[i].attrSet('target', '_blank')
  tokens[i].attrSet('rel', 'noopener noreferrer nofollow')
  return self.renderToken(tokens, i, options)
}
const escape = md.utils.escapeHtml
function formula(tex: string, displayMode: boolean) {
  if (tex.length > 2048) return escape(tex)
  try {
    return katex.renderToString(tex, {
      displayMode,
      throwOnError: true,
      trust: false,
      strict: 'error',
      maxExpand: 200,
      maxSize: 16,
      output: 'html',
    })
  } catch {
    return escape(tex)
  }
}
md.inline.ruler.before('escape', 'math', (state, silent) => {
  const { src, pos } = state
  const start = ['$$', '\\[', '\\(', '$'].find((k) => src.startsWith(k, pos))
  if (!start) return false
  const end = start === '\\[' ? '\\]' : start === '\\(' ? '\\)' : start
  const last = src.indexOf(end, pos + start.length)
  if (last <= pos + start.length || last + end.length > state.posMax) return false
  if (!silent) {
    const t = state.push('math', '', 0)
    t.content = src.slice(pos + start.length, last)
    t.block = start === '$$' || start === '\\['
  }
  state.pos = last + end.length
  return true
})
md.renderer.rules.math = (tokens, i) => formula(tokens[i].content, tokens[i].block)
md.renderer.rules.code_block = md.renderer.rules.fence = (tokens, i) => {
  const t = tokens[i]
  const lang = (t.info || '').trim().split(/\s/)[0].slice(0, 24)
  if (lang === 'math') return formula(t.content, true)
  return (
    '<div class="snippet"><div>' +
    escape(lang || '代码') +
    '<button type="button" data-copy>复制代码</button></div><pre><code>' +
    escape(t.content) +
    '</code></pre></div>'
  )
}
export function render(text: string) {
  try {
    return md.render(text)
  } catch {
    return escape(text)
  }
}
