"""Contract §2 evidence over the real /mcp route: the server reads the quoted passage as library_read would (the anchor's Markdown section, at
most 20 PDF pages), compares after NFKC, dropping all whitespace and hyphens, and casefolding; a rewritten sentence is 422 evidence_quote, an
unreadable or hidden location not_found, a quote under 10 characters after normalising validation_error. Source status quote / paper / none."""
from __future__ import annotations

from .conftest import Graph, hide, items, quoted, where

CLIP = 'the policy does not collapse into low entropy, which keeps exploration alive'  # the file breaks the line after 'into'
LOSS = 'longer responses a proportionate weight'
QUOTE_REFUSED = 'not in the cited text'  # adapted: over MCP, evidence_quote is told apart from validation_error only by its message

def md(quote, anchor='Clip-Higher', path='rl/dapo.md', folder='Wiki'):
    return quoted(folder, path, quote, anchor=anchor)

def page(quote, pages):
    return quoted('Wiki', 'papers/dapo.pdf', quote, pages=pages)

def test_markdown_quotes_are_checked_within_the_anchor_section_and_refusals_write_nothing(client, folders):
    g = Graph(client)
    pr = g.node('problem', 'Entropy collapse')
    techniques = iter([g.node('technique', name) for name in ('DAPO', 'Clip-Cov', 'KL-Cov')])
    first = g.write('relation', source=next(techniques), type='solves', target=pr, evidence=md(CLIP))['relation']
    assert first['source_status'] == 'quote' and first['evidence']['quote'] == CLIP and first['evidence']['paper'] is None, first
    assert (first['evidence']['location']['folder'], first['evidence']['location']['path'], first['evidence']['location']['anchor']) == ('Wiki', 'rl/dapo.md', 'Clip-Higher')
    g.relate(next(techniques), 'solves', pr, evidence=md('ＤＡＰＯ RAISES the upper clip-range so the policy'))  # NFKC, case and hyphen
    short = g.node('problem', 'Short answers dominate the update', evidence=md(LOSS, anchor='Token-level loss'))
    assert g.read(node=short)['node']['source'] == 'quote'
    before = (g.read(), g.everything())
    t = next(techniques)
    for evidence in (md(LOSS), md('DAPO increases the upper clipping range so the policy keeps its entropy'),
                     md('the policy does not collapse into high entropy')):
        assert QUOTE_REFUSED in g.refused('relation', source=t, type='solves', target=pr, evidence=evidence), evidence
    hide(client, folders['Wiki'], 'private')
    for evidence in (md(CLIP, anchor='Missing heading'), md(CLIP, path='rl/none.md'), md(CLIP, folder='Nowhere'),
                     md('Policy entropy drops sharply in the first hundred steps', anchor='Entropy', path='private/notes.md')):
        assert 'not found' in g.refused('relation', source=t, type='solves', target=pr, evidence=evidence), evidence
    assert 'not found' in g.refused('node', type='finding', name='Entropy drops early', condition='GRPO',
                                    evidence=md('Policy entropy drops sharply', anchor='Entropy', path='private/notes.md'))
    for evidence in (md('l o w - e n t r o p'), md('x' * 9), md('y' * 501), {'quote': CLIP}, {'quote': CLIP, 'location': None}):
        assert QUOTE_REFUSED not in g.refused('relation', source=t, type='solves', target=pr, evidence=evidence), evidence  # validation_error
    assert (g.read(), g.everything()) == before

def test_pdf_quotes_survive_lost_spaces_and_broken_lines_and_stay_within_their_pages(client, folders):
    g = Graph(client)
    text = g.call('library_read', {'folder': 'Wiki', 'path': 'papers/dapo.pdf', 'pages': '1'})[1]['text']
    assert 'theDecoupled' in text and 'DeepSeek-\nR1' in text, text  # what pypdf really gives for this fixture (contract preamble)
    pr = g.node('problem', 'Sample inefficiency in long RL runs')
    t = [g.node('technique', name) for name in ('DAPO', 'Dynamic sampling', 'Clip-Higher', 'Overlong shaping', 'Token-level loss')]
    for n, (quote, pages) in enumerate((('We propose the Decoupled Clip and Dynamic sAmpling Policy Optimization (DAPO) algorithm', '1'),
                                        ('beats DeepSeek-R1-Zero-Qwen-32B with half of the training steps', '1'),
                                        ('keeps the policy entropy from collapsing early', '2'), ('keeps the policy entropy from collapsing early', '1-2'))):
        made = g.write('relation', source=t[n], type='solves', target=pr, evidence=page(quote, pages))['relation']
        assert made['source_status'] == 'quote' and str(made['evidence']['location']['pages']) == pages, made
    count = len(g.everything())
    assert QUOTE_REFUSED in g.refused('relation', source=t[4], type='solves', target=pr, evidence=page('keeps the policy entropy from collapsing early', '1'))
    assert QUOTE_REFUSED in g.refused('relation', source=t[4], type='solves', target=pr, evidence=page('We propose the Coupled Clip and Dynamic Sampling', '1'))
    assert len(g.everything()) == count and len(items(g.read(node=pr)['incoming'])) == 4

def test_source_status_is_quote_paper_or_none_and_unsourced_lists_the_none_items(client, folders):
    g = Graph(client)
    pa = g.made('paper', title='DAPO: An Open-Source LLM Reinforcement Learning System at Scale', locations=[where('Wiki', 'papers/dapo.pdf')])
    pr = g.node('problem', 'Entropy collapse')
    by_paper = g.node('problem', 'Reward noise', evidence={'paper': pa})
    fi_none = g.node('finding', 'Entropy falls early', condition='GRPO on Qwen2.5-7B')
    fi_quote = g.node('finding', 'Clipping keeps entropy up', condition='DAPO runs', evidence=md(CLIP))
    t = [g.node('technique', name) for name in ('DAPO', 'Clip-Cov', 'KL-Cov')]
    r_paper = g.relate(t[0], 'solves', pr, evidence={'paper': pa})
    r_both = g.relate(t[1], 'solves', pr, evidence={'paper': pa, **md(CLIP)})
    r_none = g.relate(t[2], 'solves', pr)
    g.refused('relation', source=t[2], type='causes', target=pr, evidence={'paper': '00000000-0000-4000-8000-000000000000'})
    status = {r['id']: r['source_status'] for r in items(g.read(node=pr)['incoming'])}
    assert status == {r_paper: 'paper', r_both: 'quote', r_none: 'none'}, status
    both = next(r for r in items(g.read(node=pr)['incoming']) if r['id'] == r_both)
    assert both['evidence']['paper']['id'] == pa and both['evidence']['quote'] == CLIP, both
    assert {i: g.read(node=i)['node']['source'] for i in (pr, by_paper, fi_none, fi_quote)} == {pr: 'none', by_paper: 'paper', fi_none: 'none', fi_quote: 'quote'}
    assert all('source' not in g.read(node=i)['node'] for i in t)
    unsourced = g.read(unsourced=True)
    assert sorted(n['id'] for n in items(unsourced['nodes'])) == sorted([pr, fi_none]) and [r['id'] for r in items(unsourced['relations'])] == [r_none], unsourced
    assert g.read()['unsourced'] == 3
