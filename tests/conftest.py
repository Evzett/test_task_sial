# -*- coding: utf-8 -*-
"""Порядок: сначала быстрые и самые строгие тесты (golden, эталон), потом API и подпроцессы.

С `pytest -x` мутант отбрасывается на первом упавшем тесте, поэтому мутационный прогон
(tests/run_mutation.py) идёт в разы быстрее. На результат обычного прогона порядок не влияет.
"""
_FIRST = ("test_golden.py", "test_systems_colors_gost_wishes.py", "test_edge_cases_20.py")


def pytest_collection_modifyitems(config, items):
    def rank(item):
        name = item.fspath.basename
        slow = "api" in item.name or "manual_pack" in item.name or "bootstrap" in item.name
        return (_FIRST.index(name) if name in _FIRST else len(_FIRST), slow)
    items.sort(key=rank)
