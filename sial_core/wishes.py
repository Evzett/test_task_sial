# -*- coding: utf-8 -*-
"""
Детерминированное применение пожеланий пользователя к заказу (без ИИ).

Работает и в демо-режиме, и как страховка после распознавания чертежа моделью: если модель
забыла учесть пожелание, оно всё равно применится. Поддерживаемые формулировки (по предложениям):
  * «В-1 в RAL 7024», «Д-1, Д-2 цвет антрацит», «все витражи RAL 9016», «двери чёрные»;
  * «сэндвич внизу Д-1», «во всех дверях низ сэндвич»;
  * «ленивая (пассивная) створка справа», «у Д-2 пассивная слева»;
  * «открывание внутрь у Д-1»;
  * «исключить Д-5», «без В-2»;
  * «Д-1 — 3 шт.»;
  * «стеклопакет 32 мм» / «заполнение 4х16х4».
Всё, что не удалось распознать, не выдумывается: пользователь получает уведомление WISH_UNPARSED.
"""
import re
from typing import List, Optional, Tuple

from sial_core.catalog import ral_code, _STD_RX, _parse_thickness
from sial_core.notices import NoticeCollector

_MARK_RX = re.compile(r"(?<![А-ЯA-Zа-я])([ВДОвдо][пП]?\s?-\s?\d{1,3}[а-яa-z]?)(?![\dА-Яа-я])")
_SPLIT_RX = re.compile(
    r"[.;\n]+|,\s*(?=(?:а\s|и\s)?\s*(?:[ВДОвдо][пП]?\s?-\s?\d|все|двер|витраж|у\s|для|во?\s|сэндвич|ленив|пассивн|исключ|без|открыв|стекл|заполн|цвет))",
    re.I,
)
_COLOR_STOP_RX = re.compile(
    r"(?<![а-яё])(?:а|и|в|во|у|для|на|все[а-яё]*|витраж[а-яё]*|двер[а-яё]*|издели[а-яё]*|створк[а-яё]*|"
    r"цвет[а-яё]*|покрас[а-яё]*|окрас[а-яё]*|сделать|сделайте|нужен|нужно|хочу|пусть|будет|будут)(?![а-яё])",
    re.I,
)


def _norm_mark(m: str) -> str:
    m = re.sub(r"\s+", "", m)
    return m[0].upper() + m[1:].lower() if len(m) > 1 and m[1].lower() == "п" else m.upper()


def _targets(clause: str, order: dict, for_color: bool = False) -> Tuple[List[dict], str]:
    """
    Изделия, к которым относится фраза: по маркам, по типу («витраж», «двер») или все.
    Для цвета «все двери» — только отдельностоящие двери: дверь в витраже окрашивается в цвет витража.
    """
    prods = order.get("products") or []
    marks = {_norm_mark(m) for m in _MARK_RX.findall(clause)}
    if marks:
        found = [p for p in prods if _norm_mark(str(p.get("mark", ""))) in marks]
        return found, ", ".join(sorted(marks))
    low = clause.lower()
    if "витраж" in low:
        return [p for p in prods if p.get("kind") == "vitrage"], "все витражи"
    if "двер" in low or "створк" in low:
        if for_color:
            return [p for p in prods if p.get("kind") != "vitrage"], "отдельностоящие двери (двери в витражах — в цвет витража)"
        return [p for p in prods if p.get("kind") != "vitrage" or any("door" in b for b in p.get("bays") or [])], "все двери"
    return list(prods), "все изделия"


def _color_from(clause: str) -> Optional[str]:
    code = ral_code(clause)
    if code is not None:
        return f"RAL {code}"
    if re.search(r"сэндвич|сендвич|ленив|пассивн|открыв|исключ|стекл|заполн", clause, re.I):
        m = _STD_RX.search(clause)
        return m.group(0).capitalize() if m else None
    rest = _COLOR_STOP_RX.sub(" ", _MARK_RX.sub(" ", clause))
    rest = re.sub(r"[\s,:;—«»\"']+", " ", rest).strip(" -")
    return rest[:40].capitalize() if rest else None


def _door_dicts(p: dict) -> List[dict]:
    if p.get("kind") == "vitrage":
        return [b["door"] for b in p.get("bays") or [] if isinstance(b.get("door"), dict)]
    return [p]


def apply_wishes(order: dict, text: str) -> Tuple[dict, NoticeCollector]:
    nc = NoticeCollector()
    text = str(text or "").strip()
    if not text:
        return order, nc
    applied, unparsed = [], []
    clauses = []
    for sentence in re.split(r"[.;\n]+", text):
        prev_marks = ""
        for part in [c.strip() for c in _SPLIT_RX.split(sentence) if c and c.strip()]:
            own = _MARK_RX.findall(part)
            if own:
                prev_marks = " ".join(own)
            elif prev_marks and not re.search(r"витраж|двер|все|изделия", part, re.I):
                part = f"{prev_marks} {part}"   # «Д-1 и Д-2 цвет графит, пассивная слева» — та же марка
            clauses.append(part)
    for clause in clauses:
        low = clause.lower()
        hit = False
        targets, label = _targets(clause, order)
        marks_in_clause = {_norm_mark(m) for m in _MARK_RX.findall(clause)}
        missing = marks_in_clause - {_norm_mark(str(p.get("mark", ""))) for p in order.get("products") or []}

        if re.search(r"исключ|убер|не\s+счит|без\s+[вдо]", low) and marks_in_clause:
            hit = True
            keep = []
            for p in order.get("products") or []:
                if _norm_mark(str(p.get("mark", ""))) in marks_in_clause:
                    order.setdefault("excluded", []).append({"mark": p["mark"], "reason": "Исключено по пожеланию пользователя"})
                else:
                    keep.append(p)
            order["products"] = keep
            if marks_in_clause - missing:
                applied.append(f"исключено: {', '.join(sorted(marks_in_clause - missing))}")
            missing_note = missing
        else:
            missing_note = missing
            if re.search(r"сэндвич|сендвич|глух\w* (?:панел|низ)", low):
                hit = True
                for p in targets:
                    p["bottom_fill"] = "sandwich"
                applied.append(f"сэндвич внизу створок: {label}")
            side = "right" if re.search(r"справа|правая|правую", low) else ("left" if re.search(r"слева|левая|левую", low) else None)
            if re.search(r"ленив|пассивн", low) and side:
                hit = True
                for p in targets:
                    for d in _door_dicts(p):
                        d["lazy_side"] = side
                applied.append(f"пассивная створка {'справа' if side == 'right' else 'слева'}: {label}")
            if re.search(r"открыв\w*\s+внутр|внутрь", low):
                hit = True
                for p in targets:
                    for d in _door_dicts(p):
                        d["opening"] = "inward"
                applied.append(f"открывание внутрь: {label}")
            if re.search(r"стекл|спд|спо|заполн|пакет", low) and not re.search(r"сэндвич|сендвич", low):
                t, _ = _parse_thickness(clause)
                if t:
                    hit = True
                    old = order.get("glass")
                    order["glass"] = clause
                    applied.append(f"заполнение {t} мм (вместо «{old}»)")
            mq = re.search(r"(\d{1,3})\s*(?:шт|штук|изд)", low)
            if mq and marks_in_clause:
                hit = True
                for p in targets:
                    p["qty"] = int(mq.group(1))
                applied.append(f"количество {mq.group(1)} шт.: {label}")
            if re.search(r"цвет|ral|рал|покрас|окрас", low) or (_STD_RX.search(clause) and not hit):
                col = _color_from(clause)
                if col:
                    hit = True
                    c_targets, c_label = _targets(clause, order, for_color=True)
                    for p in c_targets:
                        p["color"] = col
                    applied.append(f"цвет «{col}»: {c_label}")
        if missing_note:
            nc.add("warning", "WISH_UNKNOWN_MARK",
                   f"В пожеланиях упомянуты марки {', '.join(sorted(missing_note))}, которых нет среди рассчитываемых изделий — пожелание к ним не применено.")
        if not hit:
            unparsed.append(clause)
    if applied:
        nc.add("info", "WISH_APPLIED", "Учтены пожелания: " + "; ".join(applied) + ".")
    if unparsed:
        nc.add("warning", "WISH_UNPARSED",
               "Не удалось однозначно применить пожелания: «" + "»; «".join(unparsed)
               + "» — они переданы ИИ как текст, но автоматически не проверены; уточните формулировку или задайте поле вручную.")
    return order, nc
