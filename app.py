# -*- coding: utf-8 -*-
"""
Веб-сервис «ИИ-конструктор СИАЛ» (FastAPI + OpenRouter + расчётный движок).
Локальный запуск:  uvicorn app:app --reload --port 8000
"""
import base64, io, json, os, re, uuid, zipfile
from pathlib import Path

import httpx
import pdfplumber
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import engine, kb_sial as KB, rag_qdrant, report
from sial_core.wishes import apply_wishes

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
RUNS.mkdir(exist_ok=True)

app = FastAPI(title="ИИ-конструктор СИАЛ (КП50 + КПТ74)")
app.mount("/runs", StaticFiles(directory=str(RUNS)), name="runs")


def _get_env(name: str, default: str = "") -> str:
    if os.environ.get(name):
        return os.environ[name].strip()
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return default


def _resolve_provider(provider: str, key_mode: str, user_api_key: str):
    """Возвращает (base_url, api_key, provider_name) для RouterAI или OpenRouter."""
    prov = (provider or _get_env("DEFAULT_PROVIDER", "routerai")).strip().lower()
    if prov == "routerai":
        base_url = _get_env("ROUTERAI_BASE_URL", "https://routerai.ru/api/v1").rstrip("/")
        srv_key = _get_env("ROUTERAI_API_KEY")
    else:
        prov = "openrouter"
        base_url = "https://openrouter.ai/api/v1"
        srv_key = _get_env("OPENROUTER_API_KEY")
    key = user_api_key.strip() if key_mode == "custom" else (srv_key or user_api_key.strip())
    return base_url, key, prov


def _extract_pdf_inputs(raw_bytes: bytes, filename: str):
    """Конвертирует PDF (или картинку) в base64 PNG + извлекает текст чертежа."""
    ext = Path(filename).suffix.lower()
    images_b64, text_parts = [], []
    if ext == ".pdf":
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for i, page in enumerate(pdf.pages[:3]):  # до 3 страниц чертежа
                txt = (page.extract_text() or "").strip()
                if txt:
                    text_parts.append(f"--- Страница {i + 1} ---\n{txt}")
                im = page.to_image(resolution=200).original
                buf = io.BytesIO()
                im.save(buf, format="PNG")
                images_b64.append(base64.b64encode(buf.getvalue()).decode("ascii"))
    else:
        images_b64.append(base64.b64encode(raw_bytes).decode("ascii"))
    return images_b64, "\n\n".join(text_parts)


def _load_kb_manifest():
    return json.loads((ROOT / "knowledge_base" / "manifest.json").read_text(encoding="utf-8"))


def _build_llm_prompt(color: str, glass: str, vitrage_sys: str, door_sys: str):
    sys_prompt = (ROOT / "prompts" / "01_system_prompt.md").read_text(encoding="utf-8")
    manifest = _load_kb_manifest()
    kb_parts = []
    for doc in sorted(manifest["documents"], key=lambda d: d["priority"]):
        if doc.get("load_in_prompt", True):
            txt = (ROOT / "knowledge_base" / doc["file"]).read_text(encoding="utf-8")
            kb_parts.append(f"<!-- KB:{doc['id']} | {doc['title']} -->\n{txt}")
    return (
        sys_prompt
        + "\n\n---\n# МОДУЛЬНАЯ БАЗА ЗНАНИЙ СИАЛ (v" + manifest["kb_version"] + ")\n"
        + "\n\n---\n".join(kb_parts)
        + "\n\n---\n# СТРОГИЙ ФОРМАТ ОТВЕТА\n"
        + "Верни ТОЛЬКО валидный JSON (без markdown-обёртки и пояснений) по схеме из Шага 3.\n"
        + f"Параметры заказа от пользователя: витражи={vitrage_sys}, двери={door_sys}, "
        + f"заполнение={glass}, цвет={color}.\n"
        + "Если на чертеже таблица и эскиз расходятся по размеру — принимай размер с эскиза и укажи это в note.\n"
        + "ПРАВИЛА ДЛЯ ЧЕРТЕЖЕЙ БЕЗ ТАБЛИЦЫ ИЛИ БЕЗ ПОДПИСЕЙ:\n"
        + "1) Если таблицы спецификации нет, но есть эскизы с подписями и размерами — извлекай изделия прямо с эскизов (qty=1, если количество не подписано).\n"
        + "2) Если нет ни таблицы, ни текстовых марок, но на эскизах указаны ЧИСЛА РАЗМЕРОВ (мм) — присвой временные марки В-1/Д-1, сними размеры и обязательно запиши в note: «На чертеже нет таблицы и марок — проверьте количество и назначение».\n"
        + "3) Если на чертеже ВООБЩЕ НЕТ ЧИСЕЛ РАЗМЕРОВ (пустая сетка, фото, текст без габаритов) — ЗАПРЕЩЕНО придумывать размеры из головы! Верни \"products\": [] и добавь в \"excluded\" запись с причиной «Отсутствуют размеры на чертеже».\n"
        + "4) Если подписи или цифры на чертеже размыты/нечитаемы — НЕ угадывай их, а прямо укажи в поле note изделия: «Часть подписей на чертеже нечитаема — требуется ручная проверка»."
    )


def _parse_json_from_llm(text: str) -> dict:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"):text.rfind("}") + 1]
    return json.loads(raw)


async def _call_llm(base_url: str, api_key: str, model: str, images_b64: list, pdf_text: str,
                    color: str, glass: str, vitrage_sys: str, door_sys: str, custom_prompt: str = "") -> dict:
    prompt = _build_llm_prompt(color, glass, vitrage_sys, door_sys)
    extra_rules = (
        "\n\nЕсли пользователь указал особые пожелания по отдельным изделиям (например, разные цвета по маркам, "
        "сэндвич внизу конкретной двери, сторона ленивой створки, исключить какую-то марку) — "
        "записывай это прямо в нужное изделие в JSON через поля: `color` (напр. \"RAL 7024\"), "
        "`bottom_fill` (\"sandwich\" или \"same\"), `lazy_side` (\"left\" или \"right\"), "
        "`opening` (\"outward\" или \"inward\"). Если пожелание противоречит чертежу или системе СИАЛ "
        "(например, ленивая створка у однопольной двери), НЕ меняй геометрию чертежа — оставь значения с чертежа "
        "и опиши конфликт в поле `note` изделия. Никогда не придумывай размеры, которых нет на чертеже."
    )
    content = [{
        "type": "text",
        "text": (
            f"Извлеки геометрию алюминиевых конструкций из чертежа.\n"
            f"Системы: витражи {vitrage_sys}, двери {door_sys}. Заполнение: {glass}. Цвет по умолчанию: {color}.\n"
            + (f"\nДОПОЛНИТЕЛЬНЫЕ ПОЖЕЛАНИЯ ПОЛЬЗОВАТЕЛЯ (обязательно учти!):\n{custom_prompt}\n" if custom_prompt.strip() else "")
            + (f"\nИзвлечённый текст PDF:\n{pdf_text}\n" if pdf_text else "")
            + "\nВерни строго JSON по схеме."
        ),
    }]
    for b64 in images_b64:
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})

    rag_hits = rag_qdrant.search(f"{vitrage_sys} {door_sys} {glass} {custom_prompt[:150]} {pdf_text[:300]}", top_k=6)
    rag_block = ""
    if rag_hits:
        rag_block = "\n\n---\n# ФРАГМЕНТЫ ИЗ QDRANT RAG (ПО КАТАЛОГАМ СИАЛ)\n" + "\n\n".join(
            f"[{h['source_file']}, с.{h['page']}, score={h['score']}]\n{h['text'][:600]}" for h in rag_hits
        )

    payload = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": prompt + extra_rules + rag_block},
            {"role": "user", "content": content},
        ],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "http://localhost:8000",
        "X-Title": "SIAL AI Calculator",
    }
    last_err = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=150.0) as client:
                r = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            if r.status_code >= 500 and attempt == 0:
                last_err = f"HTTP {r.status_code}"
                continue
            if r.status_code >= 400:
                raise HTTPException(status_code=502, detail=f"LLM API error {r.status_code}: {r.text[:400]}")
            data = r.json()
            msg = data["choices"][0]["message"]["content"] or ""
            order = _parse_json_from_llm(msg)
            break
        except HTTPException:
            raise
        except Exception as e:
            last_err = str(e)
            if attempt == 1:
                raise HTTPException(status_code=422, detail=f"Не удалось разобрать ответ модели после 2 попыток: {last_err}")
    order.setdefault("color", color)
    order.setdefault("glass", glass)
    order.setdefault("order", "AI-001")
    order.setdefault("object", "Расчёт по чертежу")
    order.setdefault("excluded", [])
    return order


def _run_calc_pipeline(order: dict, extra_notices=None) -> dict:
    order, pre_nc = engine.normalize_order_with_notices(order)
    if not order["products"]:
        excl_cnt = len(order.get("excluded") or [])
        extra = f" (исключено по ГОСТ: {excl_cnt} поз.)" if excl_cnt else ""
        raise HTTPException(
            status_code=422,
            detail=f"Недостаточно данных для расчёта: на чертеже не найдено алюминиевых конструкций СИАЛ{extra}. Проверьте файл или задайте JSON вручную.",
        )
    run_id = uuid.uuid4().hex[:10]
    out_dir = RUNS / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "order.json").write_text(json.dumps(order, ensure_ascii=False, indent=2), encoding="utf-8")

    c, spec, cutting = engine.run(order)
    # Объединяем предвалидационные уведомления с расчётными (раскрой, подбор системы/стекла)
    c.notices.extend(pre_nc.items)
    if extra_notices is not None:
        c.notices.extend(extra_notices.items)
    warnings = c.notices.to_strings()
    notices = c.notices.to_dicts()
    _, area = report.vedomost(order, str(out_dir))
    _, ok, n = report.specification(order, spec, cutting, c, str(out_dir), area)
    report.vedomost_docx(order, str(out_dir), area)
    report.specification_docx(order, spec, str(out_dir), area)
    glass_info = KB.parse_glass(order)
    # Шапка результата — по фактической спецификации выбранных систем, а не по таблице КПТ74:
    # у холодных КП45/КП40 термовставок нет, у СТ71/ST62/… свои штапики.
    roles = c.R or {}
    beads = [roles[k] for k in ("v_bead", "v_facade_bead", "d_glass_bead") if roles.get(k)]
    thermos = [roles["v_thermo"]] if roles.get("v_thermo") else []
    glass_info["bead"] = ", ".join(beads) or "нет"
    glass_info["thermo"] = ", ".join(thermos) or "нет (холодная система)"

    sketches = [
        {"mark": p["mark"], "url": f"/runs/{run_id}/sketch_{p['mark']}.png",
         "size": f"{p['W']}×{p['H']}", "qty": p["qty"], "system": p.get("system", "")}
        for p in order["products"]
    ]
    total_mass = round(sum(s["mass"] or 0 for s in spec), 2)
    return {
        "run_id": run_id,
        "order": order,
        "warnings": warnings,
        "notices": notices,
        "glass_info": glass_info,
        "summary": {
            "items_qty": sum(p["qty"] for p in order["products"]),
            "area_m2": round(area, 2),
            "glass_m2": round(c.d["S_glass"], 2),
            "profile_kg": total_mass,
            "positions": len(spec),
            "ref_match": (
                f"{ok}/{n}"
                if order.get("order") == "1797"
                and KB._norm_sys(order.get("vitrage_system") or "КП50") == "КП50"
                and KB._norm_sys(order.get("door_system") or "КПТ74") == "КПТ74"
                else None
            ),
        },
        "sketches": sketches,
        "spec": spec,
        "excluded": order.get("excluded", []),
        "downloads": {
            "vedomost": f"/runs/{run_id}/Ведомость_изделий.xlsx",
            "specification": f"/runs/{run_id}/Спецификация_материалов.xlsx",
            "vedomost_docx": f"/runs/{run_id}/Ведомость_изделий.docx",
            "specification_docx": f"/runs/{run_id}/Спецификация_материалов.docx",
            "json": f"/runs/{run_id}/order.json",
        },
    }


@app.get("/", response_class=HTMLResponse)
def index():
    return (ROOT / "web" / "index.html").read_text(encoding="utf-8")


@app.get("/api/download/prompt")
def download_prompt():
    p = ROOT / "prompts" / "01_system_prompt.md"
    return FileResponse(str(p), filename="01_system_prompt.md", media_type="text/markdown; charset=utf-8")


@app.get("/api/download/skill")
def download_skill():
    """Отдаёт готовый самодостаточный Agent Skill (1 файл SKILL.md)."""
    p = ROOT / "skill" / "sial-aluminum-calc" / "SKILL.md"
    return FileResponse(str(p), filename="SKILL.md", media_type="text/markdown; charset=utf-8")


@app.get("/api/download/skill-pack")
def download_skill_pack():
    """Отдаёт папку скилла sial-aluminum-calc (SKILL.md + scripts/bootstrap_kb.py) в ZIP."""
    skill_root = ROOT / "skill" / "sial-aluminum-calc"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(skill_root.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                z.write(p, f"sial-aluminum-calc/{p.relative_to(skill_root).as_posix()}")
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="sial-aluminum-calc-skill.zip"'},
    )


@app.get("/api/download/kb-pack")
def download_kb_pack():
    """Отдаёт отдельно полную базу знаний СИАЛ (Markdown + 1642 профиля + 389 комплектующих)."""
    kb_dir = ROOT / "knowledge_base"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(kb_dir.iterdir()):
            if p.is_file() and p.suffix in (".md", ".json"):
                z.write(p, f"knowledge_base/{p.name}")
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="sial_knowledge_base.zip"'},
    )


@app.get("/api/download/manual-pack")
def download_manual_pack():
    """Отдаёт готовый ZIP с файлами базы знаний и скриптами для ручной настройки в ChatGPT / Claude / Gemini."""
    files = [
        ("01_system_prompt.md", ROOT / "prompts" / "01_system_prompt.md"),
        ("01_gost_and_filtering.md", ROOT / "knowledge_base" / "01_gost_and_filtering.md"),
        ("02_sial_kp50_facade.md", ROOT / "knowledge_base" / "02_sial_kp50_facade.md"),
        ("03_sial_kpt74_doors.md", ROOT / "knowledge_base" / "03_sial_kpt74_doors.md"),
        ("04_glazing_seals_colors.md", ROOT / "knowledge_base" / "04_glazing_seals_colors.md"),
        ("07_catalog_kp50_all_profiles.md", ROOT / "knowledge_base" / "07_catalog_kp50_all_profiles.md"),
        ("08_catalog_kpt74_all_profiles.md", ROOT / "knowledge_base" / "08_catalog_kpt74_all_profiles.md"),
        ("09_catalog_all_accessories.md", ROOT / "knowledge_base" / "09_catalog_all_accessories.md"),
        ("kb_sial.py", ROOT / "kb_sial.py"),
        ("engine.py", ROOT / "engine.py"),
        ("report.py", ROOT / "report.py"),
        ("reference_1797.py", ROOT / "reference_1797.py"),  # нужен report.py для сверки 55/55
    ]
    # Расчётное ядро и каталоги: без них engine.py / kb_sial.py не импортируются
    # (sial_core/catalog.py читает ../knowledge_base/*.json относительно себя).
    for p in sorted((ROOT / "sial_core").glob("*.py")):
        files.append((f"sial_core/{p.name}", p))
    for p in sorted((ROOT / "knowledge_base").iterdir()):
        if p.is_file() and p.suffix in (".md", ".json") and p.name != "rag_stats.json":
            files.append((f"knowledge_base/{p.name}", p))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for arcname, path in files:
            if path.exists():
                z.write(path, arcname)
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="SIAL_chatbot_files.zip"'},
    )


@app.get("/api/health")
def health():
    m = _load_kb_manifest()
    return {
        "status": "ok",
        "default_provider": _get_env("DEFAULT_PROVIDER", "routerai"),
        "has_routerai_key": bool(_get_env("ROUTERAI_API_KEY")),
        "has_openrouter_key": bool(_get_env("OPENROUTER_API_KEY")),
        "kb_version": m["kb_version"],
        "kb_docs": len(m["documents"]),
        "rag": rag_qdrant.get_stats(),
    }


class RagAskBody(BaseModel):
    question: str
    system_filter: str = ""
    history: list = []
    provider: str = "routerai"
    key_mode: str = "server"
    model: str = "qwen/qwen3.7-flash"
    api_key: str = ""
    top_k: int = 6


@app.post("/api/rag/ask")
async def rag_ask(body: RagAskBody):
    """Умный гибридный Qdrant RAG (синонимы + Dense + Sparse + RRF + реранкер) + диалоговый чат."""
    if not body.question or not body.question.strip():
        return {"question": "", "provider": body.provider, "rag_mode": rag_qdrant.get_stats().get("search_mode"),
                "answer": "Введите вопрос для поиска по официальным каталогам СИАЛ.", "hits": []}
    # Учитываем контекст предыдущего вопроса в поиске при уточняющих репликах
    search_q = body.question
    if body.history and len(body.question) < 60:
        prev_u = [m.get("content", "") for m in body.history if isinstance(m, dict) and m.get("role") == "user"]
        if prev_u:
            search_q = f"{prev_u[-1]} {body.question}"
    hits = rag_qdrant.search(search_q, top_k=body.top_k, system_filter=body.system_filter or None)
    stats = rag_qdrant.get_stats()
    base_url, key, prov = _resolve_provider(body.provider, body.key_mode, body.api_key)
    top_score = hits[0]["score"] if hits else 0.0
    if not hits or top_score < 0.08:
        return {
            "question": body.question, "provider": prov, "rag_mode": stats.get("search_mode"),
            "answer": "В официальных каталогах СИАЛ не найдено достоверных данных по вашему запросу. Уточните артикул или систему СИАЛ (например, КП50, КПТ74, КП45, СТ71).",
            "hits": [],
        }
    answer = None
    if key and hits:
        ctx = "\n\n".join(
            f"[Источник {i}: {h['source_file']}, с.{h['page']}]\n{h['text']}" for i, h in enumerate(hits, 1)
        )
        msgs = [{
            "role": "system",
            "content": (
                "Ты — инженер-консультант по алюминиевым системам СИАЛ (ООО «ЛПЗ «СЕГАЛ»). "
                "Отвечай строго по приведённым фрагментам из официальных каталогов СИАЛ, "
                "указывай точные артикулы, массы и ссылки на источник вида [файл.pdf, с. N]. "
                "Если данных во фрагментах не хватает — прямо скажи об этом и не придумывай."
            ),
        }]
        for h_msg in (body.history or [])[-6:]:
            if isinstance(h_msg, dict) and h_msg.get("role") in ("user", "assistant") and h_msg.get("content"):
                msgs.append({"role": h_msg["role"], "content": str(h_msg["content"])[:1200]})
        msgs.append({"role": "user", "content": f"Вопрос: {body.question}\n\nНайденные фрагменты из Qdrant:\n{ctx}"})
        payload = {"model": body.model, "temperature": 0.15, "messages": msgs}
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8000",
            "X-Title": "SIAL Qdrant RAG",
        }
        async with httpx.AsyncClient(timeout=90.0) as client:
            r = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        if r.status_code < 400:
            answer = r.json()["choices"][0]["message"]["content"]
        else:
            answer = f"Ошибка {prov} ({r.status_code}): {r.text[:300]}"
    return {"question": body.question, "provider": prov, "rag_mode": stats.get("search_mode"), "answer": answer, "hits": hits}


@app.get("/api/kb")
def get_kb():
    m = _load_kb_manifest()
    docs = []
    for d in m["documents"]:
        p = ROOT / "knowledge_base" / d["file"]
        docs.append({**d, "chars": len(p.read_text(encoding="utf-8")) if p.exists() else 0})
    return {**m, "documents": docs}


@app.get("/api/kb/search")
def search_kb(q: str = "", limit: int = 30):
    """Живой поиск по полному каталогу СИАЛ (1642 профиля + 389 комплектующих)."""
    ql = q.strip().lower()
    profs = json.loads((ROOT / "knowledge_base" / "catalog_profiles.json").read_text(encoding="utf-8"))
    accs = json.loads((ROOT / "knowledge_base" / "catalog_accessories.json").read_text(encoding="utf-8"))
    out = []
    for p in profs:
        hay = f"{p['art']} {p['purpose']} {p['systems']}".lower()
        if not ql or ql in hay:
            out.append({"kind": "Профиль", "art": p["art"], "purpose": p["purpose"],
                        "mass": f"{p['mass_kgm']} кг/м" if p.get("mass_kgm") else "",
                        "systems": p["systems"], "extra": f"Jx={p.get('Jx','—')} / Jy={p.get('Jy','—')}",
                        "page": f"с.{p['page']}"})
            if len(out) >= limit:
                break
    if len(out) < limit:
        for a in accs:
            hay = f"{a['art']} {a['purpose']} {a['systems']} {a['category']}".lower()
            if not ql or ql in hay:
                out.append({"kind": a["category"], "art": a["art"], "purpose": a["purpose"],
                            "mass": f"{a['mass']} {a['mass_unit']}" if a.get("mass") else "",
                            "systems": a["systems"], "extra": "", "page": f"с.{a['page']}"})
                if len(out) >= limit:
                    break
    return {"total_profiles": len(profs), "total_accessories": len(accs), "query": q, "results": out}


@app.post("/api/calculate")
async def calculate(
    file: UploadFile = File(None),
    order_number: str = Form(""),
    color: str = Form("Белый"),
    glass: str = Form("4х14х4х14х4 (40мм)"),
    vitrage_system: str = Form("СИАЛ КП50"),
    door_system: str = Form("СИАЛ КПТ74"),
    bottom_fill: str = Form("same"),
    lazy_side: str = Form("auto"),
    custom_prompt: str = Form(""),
    provider: str = Form("routerai"),
    key_mode: str = Form("server"),
    model: str = Form("qwen/qwen3.7-flash"),
    api_key: str = Form(""),
    demo_mode: bool = Form(False),
):
    if demo_mode:
        order = json.loads((ROOT / "input" / "order_1797.json").read_text(encoding="utf-8"))
        order["color"] = color
        order["glass"] = glass
        if order_number.strip():
            order["order"] = order_number.strip()
        elif isinstance(order.get("order"), dict):
            od = order["order"]
            if od.get("object") and not order.get("object"):
                order["object"] = str(od["object"])
            order["order"] = str(od.get("number") or od.get("order") or od.get("id") or "AI-001")
    else:
        if not file:
            raise HTTPException(status_code=400, detail="Загрузите PDF или изображение чертежа (или нажмите Демо).")
        base_url, key, prov = _resolve_provider(provider, key_mode, api_key)
        if not key:
            raise HTTPException(status_code=400, detail=f"Не задан API-ключ для {prov} (выберите ключ сервера или введите свой).")
        raw = await file.read()
        images_b64, pdf_text = _extract_pdf_inputs(raw, file.filename or "drawing.pdf")
        order = await _call_llm(base_url, key, model, images_b64, pdf_text, color, glass, vitrage_system, door_system, custom_prompt)
        if order_number.strip():
            order["order"] = order_number.strip()
        elif isinstance(order.get("order"), dict):
            od = order["order"]
            if od.get("object") and not order.get("object"):
                order["object"] = str(od["object"])
            order["order"] = str(od.get("number") or od.get("order") or od.get("id") or "AI-001")

    # Применяем выбранные в форме системы, нижнее заполнение и сторону пассивной створки
    order["vitrage_system"] = vitrage_system
    order["door_system"] = door_system
    order["bottom_fill"] = bottom_fill
    for p in order.get("products") or []:
        if p.get("kind") == "vitrage":
            p["system"] = vitrage_system
            for b in p.get("bays") or []:
                if isinstance(b.get("door"), dict):
                    b["door"]["system"] = door_system
                    if lazy_side in ("left", "right"):
                        b["door"]["lazy_side"] = lazy_side
        else:
            p["system"] = door_system
            if lazy_side in ("left", "right"):
                p["lazy_side"] = lazy_side
    # Пожелания применяются детерминированно и в демо, и после ИИ (страховка, если модель их пропустила)
    order, wish_nc = apply_wishes(order, custom_prompt)
    return _run_calc_pipeline(order, extra_notices=wish_nc)


class RecalcBody(BaseModel):
    order: dict


@app.post("/api/recalculate")
def recalculate(body: RecalcBody):
    return _run_calc_pipeline(body.order)
