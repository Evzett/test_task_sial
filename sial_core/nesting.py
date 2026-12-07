# -*- coding: utf-8 -*-
"""Линейный раскрой хлыстов профилей по алгоритму First-Fit Decreasing (FFD)."""
from typing import List, Optional
from sial_core.notices import NoticeCollector

DEFAULT_KERF = 5


def nest(
    pieces: List[float],
    bar: float,
    kerf: float = DEFAULT_KERF,
    notices: Optional[NoticeCollector] = None,
    art: str = "",
) -> List[dict]:
    """
    Раскладывает заготовки `pieces` (мм) по хлыстам длиной `bar` (мм) с учётом пропила `kerf`.
    Если заготовка длиннее одного хлыста — автоматически делит её на стыкуемые сегменты
    и добавляет явное предупреждение OVERSIZED_SPLICE (исключает занижение числа хлыстов).
    """
    usable = max(100.0, float(bar) - float(kerf))
    expanded: List[float] = []
    oversized_max = 0.0

    for raw_len in pieces:
        length = float(raw_len)
        if length <= 0:
            continue
        if length > usable:
            oversized_max = max(oversized_max, length)
            rem = length
            while rem > usable:
                expanded.append(round(usable, 1))
                rem -= usable
            if rem > 0:
                expanded.append(round(rem, 1))
        else:
            expanded.append(round(length, 1))

    if oversized_max > 0 and notices is not None:
        label = f" ({art})" if art else ""
        notices.add(
            "warning",
            "OVERSIZED_SPLICE",
            f"Заготовка{label} длиной {oversized_max:.0f} мм превышает длину хлыста {int(bar)} мм — "
            f"в раскрое учтена стыковка из нескольких хлыстов (требуется проверка конструктором).",
        )

    bars: List[dict] = []
    for length in sorted(expanded, reverse=True):
        for b in bars:
            if b["free"] >= length + kerf:
                b["cuts"].append(length)
                b["free"] = round(b["free"] - length - kerf, 1)
                break
        else:
            bars.append({"cuts": [length], "free": round(bar - length - kerf, 1)})
    return bars
