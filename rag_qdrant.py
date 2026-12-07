# -*- coding: utf-8 -*-
"""
Hybrid Qdrant RAG-движок для базы знаний СИАЛ:
  - Dense-векторы:  intfloat/multilingual-e5-small (384d, Cosine) через fastembed
                    — понимает смысл и русские синонимы («резинка» -> «уплотнитель»).
  - Sparse-векторы: TF-IDF по точным артикулам, ГОСТам и размерам (КПС266, 32 мм, ТПУ-001ММ).
  - Слияние:        нативный Qdrant RRF (Reciprocal Rank Fusion) через prefetch + FusionQuery.

Режимы Qdrant:
  - Локальный embedded (по умолчанию): knowledge_base/qdrant_db (без Docker)
  - Удалённый / Qdrant Cloud:          через QDRANT_URL и QDRANT_API_KEY в .env

Индексация:
  python rag_qdrant.py --build          # гибрид (Dense + Sparse + RRF), если установлен fastembed
Тест поиска:
  python rag_qdrant.py "резинка уплотнитель под стеклопакет КП50"
"""
import gzip, json, os, pickle, re, sys
from pathlib import Path
from typing import List, Optional

import fitz
import atexit

from qdrant_client import QdrantClient, models
from sklearn.feature_extraction.text import TfidfVectorizer

ROOT = Path(__file__).resolve().parent
CAT = ROOT / "catalog"
KB = ROOT / "knowledge_base"
QDRANT_PATH = KB / "qdrant_db"
CHUNKS_LITE_PATH = KB / "rag_chunks.json.gz"
VEC_PATH = KB / "tfidf_vectorizer.pkl"
STATS_PATH = KB / "rag_stats.json"
COLLECTION = "sial_kb"
DENSE_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DENSE_DIM = 384

SYS_RE = re.compile(
    r"(?:КПТ\d+[A-ZА-Я]*|КП\d+[A-ZА-Я]*|СТ\d+[A-ZА-Я]*|ST\d+[A-ZА-Я]*|СЛ\d+[A-ZА-Я]*|НФС|СФ\w*)",
    re.I,
)

# Актуальные уникальные PDF-каталоги (без старых версий и дублей '(1)' / '_copy_')
CORE_CATALOG_PDFS = [
    ("Katalog-KP50_02_2025-s-zakladkami.pdf", 80),
    ("Katalog-KP50K_06_2026.pdf", 60),
    ("Katalog-integrirovannykh-konstr_10_2024-1.pdf", 60),
    ("spravochnik-osn-sistem_08_2023-s-zakladkami.pdf", 120),
    ("Katalog-KP45_10_2026.pdf", 50),
    ("Katalog-KP40_09_2026.pdf", 40),
    ("Katalog-KPT78EI-_01_2024-1_copy_20240408095533.pdf", 45),
    ("Katalog-ST62-68-_09_2026.pdf", 40),
    ("Katalog-ST65-71_12_25-s-pravkami.pdf", 40),
    ("Katalog-ST85_10_2026.pdf", 40),
    ("spravochnik-NFS-(09.09.2024).pdf", 40),
    ("SIAL-KP-2024.pdf", 35),
    ("SIAL-TBP-2025-(ot-28.03.25).pdf", 35),
    ("Katalog-SF_09_2025.pdf", 35),
]

_client_cache: Optional[QdrantClient] = None
_vec_cache: Optional[TfidfVectorizer] = None
_dense_cache = None
_lite_cache = None


def _get_env(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name].strip()
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _get_dense_embedder():
    global _dense_cache
    if _dense_cache is not None:
        return _dense_cache
    # RAG_DENSE=0 — только Sparse TF-IDF: для серверов с 512 МБ памяти (модель ~220 МБ не грузится)
    if _get_env("RAG_DENSE") in ("0", "false", "no"):
        return None
    try:
        from fastembed import TextEmbedding
        _dense_cache = TextEmbedding(model_name=DENSE_MODEL, cache_dir=_get_env("FASTEMBED_CACHE_PATH") or None)
        return _dense_cache
    except Exception:
        return None


def get_client(fresh: bool = False) -> QdrantClient:
    global _client_cache
    if _client_cache is not None and not fresh:
        return _client_cache
    url = _get_env("QDRANT_URL")
    key = _get_env("QDRANT_API_KEY")
    if url:
        _client_cache = QdrantClient(url=url, api_key=key or None, timeout=60)
    else:
        QDRANT_PATH.mkdir(parents=True, exist_ok=True)
        _client_cache = QdrantClient(path=str(QDRANT_PATH))
    atexit.register(_close_client)
    return _client_cache


def _close_client() -> None:
    """Аккуратно закрывает локальный Qdrant до выключения интерпретатора (без трейсбека при выходе)."""
    global _client_cache
    if _client_cache is not None:
        try:
            _client_cache.close()
        except Exception:
            pass
        _client_cache = None


def get_vectorizer() -> TfidfVectorizer:
    global _vec_cache
    if _vec_cache is None:
        with open(VEC_PATH, "rb") as f:
            _vec_cache = pickle.load(f)
    return _vec_cache


def _detect_systems(text: str, filename: str = "") -> List[str]:
    found = {m.upper() for m in SYS_RE.findall(text + " " + filename)}
    return sorted(found)[:12]


# Санитайзер: убирает строки с битой кодировкой старых CAD-шрифтов (ÁΛ9E2...)
_BAD_CHAR_RE = re.compile(r"[\u00c0-\u024f\u0370-\u03ff\u25a0-\u25ff\ufffd\x00-\x08\x0b-\x1f]")


def _sanitize_text(text: str) -> str:
    clean_lines = []
    for line in str(text).splitlines():
        s = line.strip()
        if not s:
            continue
        # если в строке >=2 мусорных символов (латиница с диакритикой/греческие/квадраты) — это битый CAD-шрифт
        if len(_BAD_CHAR_RE.findall(s)) >= 2:
            continue
        s = _BAD_CHAR_RE.sub("", s).strip()
        if s:
            clean_lines.append(s)
    return "\n".join(clean_lines)


def _chunk_text(text: str, size: int = 1000, overlap: int = 150) -> List[str]:
    text = _sanitize_text(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) <= size:
        return [text] if len(text) >= 80 else []
    chunks, i = [], 0
    while i < len(text):
        chunk = text[i:i + size].strip()
        if len(chunk) >= 80:
            chunks.append(chunk)
        i += size - overlap
    return chunks


def _collect_documents() -> List[dict]:
    docs = []

    # 1. Структурированные Markdown-модули (header-based chunking по ##)
    for md in sorted(KB.glob("0[1-6]_*.md")):
        raw = md.read_text(encoding="utf-8")
        for idx, sec in enumerate(re.split(r"\n(?=##\s+)", raw)):
            sec = sec.strip()
            if len(sec) < 40:
                continue
            docs.append({
                "source_file": f"knowledge_base/{md.name}",
                "page": idx + 1,
                "doc_type": "kb_markdown",
                "systems": _detect_systems(sec, md.name),
                "text": sec[:1800],
            })

    # 2. Атомарные карточки профилей (1 642) и комплектующих (389) из официальных PDF 2026
    prof_path = KB / "catalog_profiles.json"
    if prof_path.exists():
        for p in json.loads(prof_path.read_text(encoding="utf-8")):
            txt = (
                f"Профиль СИАЛ {p['art']} — {p['purpose']}. "
                f"Системы: {p['systems']}. Масса: {p.get('mass_kgm')} кг/м, "
                f"периметр: {p.get('perimeter_mm')} мм, "
                f"Jx={p.get('Jx', '—')}, Wx={p.get('Wx', '—')}, Jy={p.get('Jy', '—')}, Wy={p.get('Wy', '—')}."
            )
            docs.append({
                "source_file": "profilei-sistem-SIAL_27.10.26.pdf",
                "page": p.get("page", 0),
                "doc_type": "profile_card",
                "systems": _detect_systems(txt),
                "text": txt,
            })

    acc_path = KB / "catalog_accessories.json"
    if acc_path.exists():
        for a in json.loads(acc_path.read_text(encoding="utf-8")):
            txt = (
                f"Комплектующая СИАЛ {a['art']} ({a['category']}) — {a['purpose']}. "
                f"Системы: {a['systems']}. Масса: {a.get('mass')} {a.get('mass_unit')}."
            )
            docs.append({
                "source_file": "komplektuyushchikh-07_2026.pdf",
                "page": a.get("page", 0),
                "doc_type": "accessory_card",
                "systems": _detect_systems(txt),
                "text": txt,
            })

    # 3. Текстовые и технические разделы уникальных PDF-каталогов из catalog/
    pdf_count = 0
    for fname, max_pg in CORE_CATALOG_PDFS:
        pdf = CAT / fname
        if not pdf.exists():
            continue
        try:
            d = fitz.open(str(pdf))
            pdf_count += 1
            total = min(len(d), max_pg)
            added = 0
            for pno in range(total):
                txt = d[pno].get_text("text") or ""
                if len(txt.strip()) < 100:
                    continue
                for ch in _chunk_text(txt, size=1050, overlap=150):
                    docs.append({
                        "source_file": pdf.name,
                        "page": pno + 1,
                        "doc_type": "catalog_pdf",
                        "systems": _detect_systems(ch, pdf.name),
                        "text": ch,
                    })
                    added += 1
            d.close()
            print(f"  [PDF] {fname}: {total} стр. -> {added} чанков", flush=True)
        except Exception as e:
            print(f"  [warn] skip {fname}: {e}", flush=True)

    print(f"Всего собрано чанков: {len(docs)} (из {pdf_count} каталогов + 2031 карточки + Markdown)", flush=True)
    return docs


def _row_to_sparse(csr_row, top_n: int = 48) -> models.SparseVector:
    idx = csr_row.indices
    dat = csr_row.data
    if len(dat) > top_n:
        order = dat.argsort()[-top_n:]
        idx = idx[order]
        dat = dat[order]
    return models.SparseVector(
        indices=idx.tolist(),
        values=[round(float(v), 4) for v in dat.tolist()],
    )


def build_index():
    docs = _collect_documents()
    texts = [f"{d['source_file']} {' '.join(d['systems'])} {d['text']}" for d in docs]

    print("1/3 Обучение Sparse TF-IDF векторизатора (артикулы, ГОСТы, размеры)...", flush=True)
    vec = TfidfVectorizer(
        lowercase=True,
        token_pattern=r"(?u)[а-яёa-z0-9][а-яёa-z0-9\-/]{1,}",
        ngram_range=(1, 2),
        max_features=30000,
        min_df=2,
        sublinear_tf=True,
    )
    mat = vec.fit_transform(texts)
    with open(VEC_PATH, "wb") as f:
        pickle.dump(vec, f)

    embedder = _get_dense_embedder()
    has_dense = embedder is not None
    dense_vecs = None
    if has_dense:
        print(f"2/3 Вычисление Dense-эмбеддингов ({DENSE_MODEL}) для {len(docs)} чанков...", flush=True)
        passages = [t[:900] for t in texts]
        dense_vecs = [v.tolist() for v in embedder.embed(passages, batch_size=64)]
    else:
        print("2/3 fastembed не установлен -> сборка в режиме Sparse (установите `pip install fastembed` для Hybrid Dense+Sparse+RRF)", flush=True)

    client = get_client(fresh=True)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    vectors_cfg = {"dense": models.VectorParams(size=DENSE_DIM, distance=models.Distance.COSINE)} if has_dense else {}
    client.create_collection(
        collection_name=COLLECTION,
        vectors_config=vectors_cfg,
        sparse_vectors_config={
            "sparse": models.SparseVectorParams(index=models.SparseIndexParams(on_disk=False))
        },
    )

    print(f"3/3 Загрузка {len(docs)} точек в Qdrant (коллекция '{COLLECTION}')...", flush=True)
    batch = 500
    for start in range(0, len(docs), batch):
        end = min(start + batch, len(docs))
        pts = []
        for i in range(start, end):
            vdict = {"sparse": _row_to_sparse(mat[i])}
            if has_dense:
                vdict["dense"] = dense_vecs[i]
            pts.append(models.PointStruct(id=i + 1, vector=vdict, payload=docs[i]))
        client.upsert(collection_name=COLLECTION, points=pts)
        print(f"  -> {end}/{len(docs)}", flush=True)

    stats = {
        "collection": COLLECTION,
        "qdrant_mode": "remote" if _get_env("QDRANT_URL") else "local_embedded",
        "search_mode": "hybrid_dense_sparse_rrf" if has_dense else "sparse_tfidf",
        "dense_model": DENSE_MODEL if has_dense else None,
        "total_chunks": len(docs),
        "vocab_size": len(vec.vocabulary_),
        "by_type": {t: sum(1 for d in docs if d["doc_type"] == t) for t in sorted({d["doc_type"] for d in docs})},
    }
    STATS_PATH.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Qdrant RAG индекс готов:", json.dumps(stats, ensure_ascii=False), flush=True)
    return stats


def is_ready() -> bool:
    return VEC_PATH.exists() and STATS_PATH.exists() and (
        QDRANT_PATH.exists() or CHUNKS_LITE_PATH.exists() or bool(_get_env("QDRANT_URL"))
    )


def _get_lite_index():
    """Лёгкий Sparse TF-IDF индекс (~15 МБ RAM вместо ~400 МБ у embedded Qdrant) для RAG_DENSE=0."""
    global _lite_cache
    if _lite_cache is None:
        with gzip.open(CHUNKS_LITE_PATH, "rt", encoding="utf-8") as f:
            chunks = json.load(f)
        vec = get_vectorizer()
        texts = [f"{d.get('source_file', '')} {' '.join(d.get('systems') or [])} {d.get('text', '')}" for d in chunks]
        mat = vec.transform(texts).astype("float32")
        _lite_cache = (chunks, mat)
    return _lite_cache


def get_stats() -> dict:
    if STATS_PATH.exists():
        return json.loads(STATS_PATH.read_text(encoding="utf-8"))
    return {"ready": False, "total_chunks": 0}


# Словарь строительных синонимов для Query Expansion (разговорный язык -> термины каталогов СИАЛ)
_SYNONYMS = {
    "резинк": "уплотнитель ТПУ КПУ EPDM притвор",
    "уплотн": "уплотнитель ТПУ-001ММ ТПУ-002ММ ТПУ-004ММ ТПУ-007ММ КПУ-06",
    "стекл": "стеклопакет СПД СПО заполнение",
    "палк": "профиль хлыст 6000 6500",
    "хлыст": "профиль длина 6000 6500 раскрой",
    "термомост": "термовставка Т50-01 Т50-02 Т50-09 терморазрыв",
    "термовставк": "термовставка Т50-01 Т50-02 Т50-09 Т50-06 Т50-07",
    "штапик": "штапик заполнение КП45416 КПС266 КП4586 КПС150 КП45419",
    "сухар": "закладная угловая импостная КП1336 КПС 1931 КП4584",
    "уголок": "закладная угловая КПС 1931 КП45430",
    "порог": "порог КПТ7495 КП4530 СТ7115 КПС1501",
    "крышк": "крышка декоративная КП45309 КП45310",
    "прижим": "держатель прижимная планка КПС 917",
    "витраж": "КП50 КП50К стойка ригель фасад КП45551",
    "двер": "КПТ74 створка рама коробка КПТ7405 КПТ7416 КПТ7410",
    "пожар": "противопожарная ДПС EI30 EI60 КПТ78EI",
}

_ART_RE = re.compile(r"(?:КПТ?\d[\w\-]*|КПС\s?\d[\w\-]*|КПП[\-\s]?\d[\w\-]*|КПУ[\-\s]?\d[\w\-]*|ТПУ[\-\s]?\d[\w\-]*|Т50[\-\s]?\d+|ST\d[\w\-]*|СТ\d[\w\-]*)", re.I)


def _expand_query(query: str) -> str:
    low = query.lower()
    extras = [exp for stem, exp in _SYNONYMS.items() if stem in low]
    return f"{query} {' '.join(extras)}" if extras else query


def search(query: str, top_k: int = 8, system_filter: Optional[str] = None) -> List[dict]:
    if not is_ready() or not query or not query.strip():
        return []
    stats = get_stats()
    expanded = _expand_query(query)
    vec = get_vectorizer()
    q_row = vec.transform([expanded])
    fetch_k = max(top_k * 4, 24)
    raw_hits = []

    if _get_env("RAG_DENSE") in ("0", "false", "no") and not _get_env("QDRANT_URL") and CHUNKS_LITE_PATH.exists():
        chunks, mat = _get_lite_index()
        scores = (mat @ q_row.astype("float32").T).toarray().ravel()
        sys_up = system_filter.strip().upper() if system_filter and system_filter.strip() else ""
        if sys_up:
            cand = [i for i, sc in enumerate(scores) if sc > 0 and sys_up in (chunks[i].get("systems") or [])]
        else:
            cand = [i for i in scores.nonzero()[0]]
        cand.sort(key=lambda i: float(scores[i]), reverse=True)
        raw_hits = [(float(scores[i]), chunks[i]) for i in cand[:fetch_k]]
    else:
        q_sparse = _row_to_sparse(q_row[0])
        flt = None
        if system_filter and system_filter.strip():
            flt = models.Filter(
                must=[models.FieldCondition(key="systems", match=models.MatchValue(value=system_filter.strip().upper()))]
            )

        client = get_client()
        use_hybrid = stats.get("search_mode") == "hybrid_dense_sparse_rrf"
        embedder = _get_dense_embedder() if use_hybrid else None

        if use_hybrid and embedder is not None:
            q_dense = next(embedder.embed([expanded])).tolist()
            prefetches = [
                models.Prefetch(query=q_dense, using="dense", filter=flt, limit=fetch_k),
            ]
            if q_sparse.indices:
                prefetches.append(models.Prefetch(query=q_sparse, using="sparse", filter=flt, limit=fetch_k))
            res = client.query_points(
                collection_name=COLLECTION,
                prefetch=prefetches,
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                limit=fetch_k,
                with_payload=True,
            )
        else:
            if not q_sparse.indices:
                return []
            res = client.query_points(
                collection_name=COLLECTION,
                query=q_sparse,
                using="sparse",
                query_filter=flt,
                limit=fetch_k,
                with_payload=True,
            )
        raw_hits = [(float(pt.score), pt.payload or {}) for pt in res.points]

    # Умный реранкер: точное совпадение артикула / толщины + приоритет чистых карточек и БЗ над сырыми CAD-страницами
    q_arts = [a.replace(" ", "").upper() for a in _ART_RE.findall(query)]
    q_mm = re.findall(r"\b(\d{2})\s*мм", query.lower())
    type_boost = {"kb_markdown": 0.14, "profile_card": 0.12, "accessory_card": 0.12, "catalog_pdf": 0.0}

    ranked = []
    for base, pl in raw_hits:
        clean_txt = _sanitize_text(pl.get("text", ""))
        if len(clean_txt) < 25:
            continue
        bonus = type_boost.get(pl.get("doc_type", ""), 0.0)
        txt_norm = clean_txt.replace(" ", "").upper()
        for a in q_arts:
            if a in txt_norm:
                bonus += 0.45
        for mm in q_mm:
            if f"{mm} мм" in clean_txt.lower() or f"{mm}мм" in clean_txt.lower():
                bonus += 0.18
        ranked.append({
            "score": round(base + bonus, 4),
            "source_file": pl.get("source_file", ""),
            "page": pl.get("page", 0),
            "doc_type": pl.get("doc_type", ""),
            "systems": pl.get("systems", []),
            "text": clean_txt,
        })
    ranked.sort(key=lambda x: x["score"], reverse=True)
    return ranked[:top_k]


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--build":
        build_index()
    else:
        q = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "штапик КПТ74 32 мм"
        print("MODE:", get_stats().get("search_mode"))
        for i, hit in enumerate(search(q, top_k=5), 1):
            print(f"{i}. [{hit['score']}] {hit['source_file']} с.{hit['page']} ({hit['doc_type']})")
            print("  ", hit["text"][:220].replace("\n", " "))
