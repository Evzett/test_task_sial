# -*- coding: utf-8 -*-
"""Структурированные уведомления пользователю о нехватке, недостоверности или коррекции данных."""
from dataclasses import dataclass, asdict
from typing import List, Optional


@dataclass(frozen=True)
class Notice:
    """Единица обратной связи для пользователя и отчётов (Excel/Word/UI)."""
    level: str            # "error" | "warning" | "info"
    code: str             # машинный код: INSUFFICIENT_DATA, UNVERIFIED_SYSTEM, OVERSIZED_SPLICE и др.
    message: str          # прямое и понятное сообщение для человека
    mark: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


class NoticeCollector:
    """Накопитель уведомлений без дубликатов с сохранением порядка."""

    def __init__(self) -> None:
        self._items: List[Notice] = []
        self._seen: set = set()

    def add(self, level: str, code: str, message: str, mark: Optional[str] = None) -> None:
        key = (level, code, message, mark)
        if key not in self._seen:
            self._seen.add(key)
            self._items.append(Notice(level=level, code=code, message=message, mark=mark))

    def extend(self, notices: List[Notice]) -> None:
        for n in notices:
            self.add(n.level, n.code, n.message, n.mark)

    @property
    def items(self) -> List[Notice]:
        return list(self._items)

    def to_dicts(self) -> List[dict]:
        return [n.to_dict() for n in self._items]

    def to_strings(self) -> List[str]:
        return [n.message for n in self._items]

    @property
    def has_errors(self) -> bool:
        return any(n.level == "error" for n in self._items)
