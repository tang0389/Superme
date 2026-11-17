"""§4 results over the real /mcp route: fields are checked; a result needs a verbatim quote; the same technique, evaluation, metric and
setting answers exists with the head; an update replaces the setting, keeps the source and re-checks the value; the value must be a number
of the quote and of the file passage the quote covers, completed at both ends (thousands commas, ".85", %, the three minus signs, no unit
conversion, too large refused), a PDF table row works and a file moved just before an update is followed. Every refused value appears
nowhere else in its section. In-process app, self-made Library in tmp_path."""
from __future__ import annotations

from .conftest import AIME, QUOTE_REFUSED, ROW, Q, results, setting, strings, where

CASES = [('Calibration', 'keeps a precision of .85 on held-out problems', 0.85, True), ('Calibration', 'keeps a precision of .85 on held-out problems', 85, False),
         ('Throughput', 'processes 1,234.5 samples per second', 1234.5, True), ('Throughput', 'processes 1,234.5 samples per second', 234.5, False),
         ('Throughput', '234.5 samples per second on eight GPUs', 234.5, False),  # the file says 1,234.5
         ('Lengths', 'GRPO 2,100, DAPO 1,250 tokens per answer', 2100, True), ('Lengths', 'GRPO 2,100, DAPO 1,250 tokens per answer', 1250, True),
         ('Steps', 'within 150 steps of training', 150, True), ('Steps', '50 steps of training on the full set', 50, False),  # the file says 150
         ('Ablation', 'changes accuracy by -2.5 points', -2.5, True), ('Ablation', 'changes accuracy by 2.5 points', 2.5, False),  # one minus too few
         ('Gain', 'raises accuracy by 4.5 points', 4.5, True), ('Gain', 'raises accuracy by -4.5 points', -4.5, False),  # one minus too many
         ('Signs', 'moves accuracy by −1.5 points', -1.5, True), ('Signs', 'moves accuracy by −1.5 points', 1.5, False),
         ('Signs', 'token-level loss by –0.8 points', -0.8, True), ('Share', 'DAPO solves 50% of the held-out problems', 50, True),
         ('Share', 'DAPO solves 50% of the held-out problems', 0.5, False),
         ('Calibration', '85 on held-out problems', 85, False), ('Glued', 'without Clip-Higher\u22122.5 points', 2.5, False),  # supervisor (review 3)
         ('Glued', 'without Clip-Higher\u22122.5 points', -2.5, True)]

def test_a_result_is_checked_needs_a_quote_and_is_found_again_by_technique_evaluation_metric_and_setting(g):
    t, d = g.node('technique', 'DAPO'), g.node('direction', 'Policy optimization')
    p = g.made('paper', title='DAPO', locations=[where('Wiki', 'papers/dapo.pdf')], node=t, role='proposes')
    aime, mix = g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on'), g.record('training_data', 'dataset', 'DAPO-Math-17K', t, 'rl')
    new = dict(technique=t, evaluation=aime, metric='avg@32', value=50.0, unit='%', setting={'model': 'Qwen2.5-32B', 'seeds': 3}, evidence={'paper': p, **AIME})
    count = len(g.everything())
    for change in ({'technique': d}, {'technique': aime}, {'evaluation': mix}, {'evaluation': t}, {'metric': ''}, {'metric': 'm' * 81}, {'value': '50.0'},
                   {'unit': 'u' * 17}, {'lower_is_better': 'yes'}, *({'setting': s} for s in ({'seeds': 0}, {'seeds': 10001}, {'seeds': 2.5},
                   {'model': 'm' * 121}, {'budget': 'b' * 121}, {'note': 'n' * 301})), {'evidence': {'paper': p}}, {'evidence': None}):
        g.refused('result', **{k: v for k, v in {**new, **change}.items() if v is not None})
    assert len(g.everything()) == count
    r = g.made('result', **new)
    again = g.write('result', **{**new, 'value': 30.0})
    assert again['status'] == 'exists' and again['result']['id'] == r, again
    other = g.made('result', **{**new, 'setting': {'model': 'Qwen2.5-7B', 'seeds': 3}})
    assert g.write('result', id=r, setting={'hardware': '8 H100'})['status'] == 'updated'
    assert QUOTE_REFUSED not in g.refused('result', id=r, value=99.0)
    assert g.write('result', id=r, value=30.0, lower_is_better=True)['status'] == 'updated'
    rows = results(g.read(node=t))
    assert set(rows) == {r, other} and (rows[r]['value'], rows[r]['unit'], rows[r]['lower_is_better'], setting(rows[r])) == (30.0, '%', True, {'hardware': '8 H100'})
    assert AIME['quote'] in strings(rows[r]) and p in strings(rows[r]), rows[r]  # no evidence given: the source stays
    assert [(x['op'], x['kind']) for x in g.log(item=r)['items']] == [('update', 'result'), ('update', 'result'), ('create', 'result')]

def test_the_value_must_be_a_number_of_the_quote_and_of_the_passage_it_comes_from(g, lib):
    t = g.node('technique', 'DAPO')
    aime = g.record('evaluation', 'benchmark', 'AIME 2024', t, 'evaluated_on')
    count = len(g.everything())
    for n, (section, quote, value, accepted) in enumerate(CASES):
        fields = dict(technique=t, evaluation=aime, metric=f'case {n}', value=value, evidence=Q(section, quote))
        if accepted:
            assert g.write('result', **fields)['status'] == 'created', fields
        else:
            assert QUOTE_REFUSED not in g.refused('result', **fields), fields
    assert QUOTE_REFUSED not in g.refused('result', technique=t, evaluation=aime, metric='huge', value=10 ** 400, evidence=AIME)
    assert 'DAPO 50.0 32.5' in g.call('library_read', {'folder': 'Wiki', 'path': 'papers/table.pdf', 'pages': '1'})[1]['text']  # one row, one line
    assert g.write('result', technique=t, evaluation=aime, metric='table', value=32.5, evidence=ROW)['status'] == 'created'
    moved = g.result(t, aime, 'moved', 50.0)
    (lib / 'Wiki/rl/results.md').rename(lib / 'Shelf/results 2025.md')
    assert g.write('result', id=moved, value=30.0)['status'] == 'updated'  # right after the move, with no read in between
    assert QUOTE_REFUSED not in g.refused('result', id=moved, value=7)
    assert len(g.everything()) == count + sum(case[3] for case in CASES) + 3
