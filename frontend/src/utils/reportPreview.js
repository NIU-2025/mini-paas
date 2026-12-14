import DOMPurify from 'dompurify'
import { marked } from 'marked'

export function safeReport(raw) {
  return DOMPurify.sanitize(marked.parse(raw), {
    ALLOWED_TAGS: ['p', 'br', 'blockquote', 'h1', 'h2', 'h3', 'li', 'ul', 'ol', 'strong', 'em',
      'pre', 'code', 'table', 'thead', 'tbody', 'tr', 'td', 'th'],
    ALLOWED_ATTR: [], ALLOW_DATA_ATTR: false
  })
}
