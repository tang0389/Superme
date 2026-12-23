import { describe, expect, it } from 'vitest'
import { prepare } from '../src/pages/Library'

describe('wiki links and anchors in Markdown', () => {
  it('become links in text and stay as written in code', () => {
    expect(prepare('See [[GRPO]] and [[GRPO|this page]].')).toBe('See [GRPO](wiki:GRPO) and [this page](wiki:GRPO).')
    expect(prepare('<a id="x y"></a>Text')).toMatch(/^\[.?\]\(anchor:x%20y\)Text$/u)
    for (const code of ['`[[a]]`', '``a ` [[a]]``', '```sh\n[[ -f x ]] && y\n```', '~~~\n<a id="b"></a>\n~~~', '  - item\n    ```\n    [[a]]\n    ```', '```\n[[never closed]]\n\nend'])
      expect(prepare(`before\n\n${code}`)).toBe(`before\n\n${code}`)
    expect(prepare('`a` [[b]] `c`\n\n```\n[[d]]\n```\n[[e]]')).toBe('`a` [b](wiki:b) `c`\n\n```\n[[d]]\n```\n[e](wiki:e)')
    expect(prepare('a lone ` tick\n\n[[b]] and `code`')).toBe('a lone ` tick\n\n[b](wiki:b) and `code`')
  })
})
