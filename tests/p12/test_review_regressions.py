"""P12 review regressions (supervisor): one test per accepted finding. P18 removed the graph-only regressions with the graph layer."""
from __future__ import annotations

from .conftest import BODY, Agent, candidates, create


def test_mixed_chinese_and_ascii_names_are_not_fuzzy_matched(start):
    """§2: Graphiti's fuzzy form keeps only ASCII, so titles with Chinese letters are matched exactly only (P18: the entity half went
    with the graph layer)."""
    with start() as active:
        create(active, title='SQLite 恢复数据库文件时要移走热日志', approach=f'mixone Qdrant 本地模式 note. {BODY}', scope='sqlite')
        result = Agent(active).do('memory_remember', title='SQLite 全文索引触发器只在索引列更新时触发',
                                  approach=f'mixtwo Qdrant library note. {BODY}', scope='sqlite')
        assert result['status'] == 'created' and candidates(result) == []  # was 'similar' with score 1.0 on 'sqlite'
