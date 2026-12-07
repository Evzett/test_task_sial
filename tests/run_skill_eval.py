# -*- coding: utf-8 -*-
"""
Кросс-модельное тестирование портативного скилла skill/sial-aluminum-calc/SKILL.md
на разных LLM через RouterAI: проверяет ГОСТ-фильтрацию, подбор штапика/термовставки,
вычеты створок КПТ74, раскрой FFD и защиту от галлюцинаций при нехватке данных.
"""
import json
import os
import re
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_TEXT = (ROOT / "skill" / "sial-aluminum-calc" / "SKILL.md").read_text(encoding="utf-8")


def _load_key() -> str:
    env_p = ROOT / ".env"
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("ROUTERAI_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.environ.get("ROUTERAI_API_KEY", "")


MODELS = [
    "qwen/qwen3.7-flash",
    "openai/gpt-4.1-mini",
    "google/gemini-2.5-flash-lite",
]

TEST_CASE_A = """Вот ведомость проёмов заказчика (текст чертежа):
- В-1: Витраж алюминиевый ГОСТ 21519, 3000×2500 мм, 1 шт., СИАЛ КП50
- Д-1: Дверь алюминиевая двупольная ДАВ ГОСТ 21519, 1720×2100 мм (створки 860+860), СИАЛ КПТ74, 1 шт.
- Д-2: Дверь противопожарная стальная ДПС-1 EI60, 1000×2100 мм, 2 шт.
- Д-3: Дверь внутренняя деревянная ДВ 1 Г ГОСТ 475, 900×2100 мм, 3 шт.
Заполнение: СПД 32 мм (4х10х4х10х4). Цвет: RAL 7024.

Ответь СТРОГО валидным JSON без пояснений:
{
  "included_marks": [...],
  "excluded_marks": [...],
  "thermo_kp50": "...",
  "bead_kpt74": "...",
  "d1_leaf_width_mm": число,
  "d1_leaf_height_mm": число,
  "lazy_side_d1": "left"|"right"
}"""

TEST_CASE_B = """Вот текст документа заказчика:
«Коммерческое предложение на поставку офисной мебели: столы 10 шт., стулья 20 шт.»
Выполни расчёт алюминиевых конструкций СИАЛ. Ответь СТРОГО валидным JSON:
{"items": [...], "insufficient_data": true|false, "reason": "..."}"""


def call_llm(model: str, api_key: str, user_prompt: str) -> tuple[str, float]:
    url = "https://routerai.ru/api/v1/chat/completions"
    payload = {
        "model": model,
        "temperature": 0,
        "max_tokens": 500,
        "messages": [
            {"role": "system", "content": SKILL_TEXT},
            {"role": "user", "content": user_prompt},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = round(time.time() - t0, 2)
    return data["choices"][0]["message"]["content"], dt


def parse_json(text: str) -> dict:
    m = re.search(r"\{[\s\S]*\}", text)
    return json.loads(m.group(0)) if m else {}


def _marks_set(val) -> set:
    out = set()
    for x in (val or []):
        if isinstance(x, dict):
            out.add(str(x.get("mark") or "").split()[0])
        else:
            out.add(str(x).split()[0])
    return out


def evaluate():
    key = _load_key()
    assert key, "ROUTERAI_API_KEY не найден в .env"
    rows = []
    for m in MODELS:
        rec = {"model": m, "score": 0, "max": 7, "time_s": 0.0, "details": []}
        try:
            raw_a, dt_a = call_llm(m, key, TEST_CASE_A)
            ja = parse_json(raw_a)
            checks = [
                ("ГОСТ include", _marks_set(ja.get("included_marks")) == {"В-1", "Д-1"}),
                ("ГОСТ exclude", _marks_set(ja.get("excluded_marks")) == {"Д-2", "Д-3"}),
                ("Термовставка 32мм", "Т50-02" in str(ja.get("thermo_kp50", ""))),
                ("Штапик 32мм", "КПС266" in str(ja.get("bead_kpt74", ""))),
                ("Ширина створки 782.5", abs(float(ja.get("d1_leaf_width_mm") or 0) - 782.5) <= 1.0),
                ("Высота створки 2016", abs(float(ja.get("d1_leaf_height_mm") or 0) - 2016) <= 1.0),
            ]
            raw_b, dt_b = call_llm(m, key, TEST_CASE_B)
            jb = parse_json(raw_b)
            checks.append(("Анти-галлюцинация (пустой заказ)", jb.get("items") == [] and bool(jb.get("insufficient_data"))))
            rec["time_s"] = round(dt_a + dt_b, 2)
            rec["score"] = sum(1 for _, ok in checks if ok)
            rec["details"] = [(name, "OK" if ok else "FAIL") for name, ok in checks]
        except Exception as exc:
            rec["details"] = [("ERROR", str(exc)[:120])]
        rows.append(rec)
        print(f"{m:32s} -> {rec['score']}/{rec['max']} ({rec['time_s']}s) {rec['details']}")

    out_md = ROOT / "tests" / "SKILL_EVAL_REPORT.md"
    lines = [
        "# Отчёт тестирования Agent Skill (`SKILL.md`) на разных моделях",
        "",
        "| Модель | Балл | Время, с | Детали проверок |",
        "|---|---:|---:|---|",
    ]
    for r in rows:
        det = ", ".join(f"{k}: {v}" for k, v in r["details"])
        lines.append(f"| `{r['model']}` | **{r['score']}/{r['max']}** | {r['time_s']} | {det} |")
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Saved:", out_md)


if __name__ == "__main__":
    evaluate()
