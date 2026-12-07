# -*- coding: utf-8 -*-
"""
Автоматическое мутационное тестирование расчётного ядра sial_core/.

Для каждого модуля строится AST, и по одной вносится типовая ошибка программиста:
  * арифметика:   +  <->  -,   *  <->  /
  * сравнения:    <  <->  <=,  >  <->  >=,  == <-> !=,  in <-> not in
  * логика:       and <-> or,  not x -> bool(x)
  * константы:    число n -> n + 1,  True <-> False
  * возвраты:     return <выражение> -> return None
Строки сообщений и документации не мутируются. Каждый мутант проверяется полным набором тестов
в отдельной копии проекта (параллельно по ядрам). Мутант «убит», если хоть один тест упал.

Запуск:  python tests/run_mutation.py [--workers 12] [--limit N] [--module calculator]
Отчёт:   tests/MUTATION_REPORT.md
"""
import argparse
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from queue import Queue

ROOT = Path(__file__).resolve().parent.parent
MODULES = ["calculator", "catalog", "validator", "gost_filter", "nesting", "systems", "wishes", "notices"]
TEST_CMD = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", "tests"]
COPY_IGNORE = shutil.ignore_patterns("catalog", "runs", "__pycache__", "*.pyc", ".env", "*.zip", "test_task_docs")

SWAP_BIN = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Div, ast.Div: ast.Mult}
SWAP_CMP = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt,
            ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In}
SWAP_BOOL = {ast.And: ast.Or, ast.Or: ast.And}


SKIP_DATA = {"_RAL_CLASSIC"}  # справочник кодов RAL проверяется отдельным тестом по составу


def _skip_ids(tree: ast.AST) -> set:
    """Узлы внутри f-строк (тексты сообщений), докстринги и справочник RAL не мутируем."""
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in SKIP_DATA for t in node.targets):
            skip.update(id(n) for n in ast.walk(node))
        if isinstance(node, ast.JoinedStr):
            skip.update(id(n) for n in ast.walk(node))
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip.add(id(first.value))
    return skip


def _kinds(node: ast.AST) -> list:
    if isinstance(node, ast.BinOp) and type(node.op) in SWAP_BIN:
        return ["binop"]
    if isinstance(node, ast.Compare):
        return [f"cmp{i}" for i, op in enumerate(node.ops) if type(op) in SWAP_CMP]
    if isinstance(node, ast.BoolOp):
        return ["bool"]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return ["not"]
    if isinstance(node, ast.Constant) and isinstance(node.value, bool):
        return ["boolconst"]
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return ["num"]
    if isinstance(node, ast.Return) and node.value is not None and not (
        isinstance(node.value, ast.Constant) and node.value.value is None
    ):
        return ["ret"]
    return []


def enumerate_mutants(module: str):
    src = (ROOT / "sial_core" / f"{module}.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    skip = _skip_ids(tree)
    mutants = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        for k in _kinds(node):
            mutants.append({"module": module, "idx": len(mutants), "kind": k, "line": getattr(node, "lineno", 0)})
    return src, mutants


class _NotToBool(ast.NodeTransformer):
    def __init__(self, target):
        self.target = target

    def visit_UnaryOp(self, node):
        self.generic_visit(node)
        if node is self.target:
            return ast.Call(func=ast.Name(id="bool", ctx=ast.Load()), args=[node.operand], keywords=[])
        return node


def build_mutant_source(src: str, m: dict) -> str:
    tree = ast.parse(src)
    skip = _skip_ids(tree)
    seen = -1
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        for k in _kinds(node):
            seen += 1
            if seen != m["idx"]:
                continue
            if k == "binop":
                node.op = SWAP_BIN[type(node.op)]()
            elif k.startswith("cmp"):
                i = int(k[3:])
                node.ops[i] = SWAP_CMP[type(node.ops[i])]()
            elif k == "bool":
                node.op = SWAP_BOOL[type(node.op)]()
            elif k == "not":
                tree = _NotToBool(node).visit(tree)
            elif k == "num":
                node.value = node.value + 1
            elif k == "boolconst":
                node.value = not node.value
            elif k == "ret":
                node.value = ast.Constant(value=None)
            return ast.unparse(ast.fix_missing_locations(tree))
    raise RuntimeError(f"mutant not found: {m}")


def original_line(module: str, line: int) -> str:
    lines = (ROOT / "sial_core" / f"{module}.py").read_text(encoding="utf-8").splitlines()
    return lines[line - 1].strip() if 0 < line <= len(lines) else ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(2, (os.cpu_count() or 4) - 4))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--module", default="")
    args = ap.parse_args()

    all_mutants, sources = [], {}
    for mod in MODULES:
        if args.module and mod != args.module:
            continue
        src, ms = enumerate_mutants(mod)
        sources[mod] = src
        all_mutants += ms
    if args.limit:
        all_mutants = all_mutants[: args.limit]
    print(f"Мутантов: {len(all_mutants)}, воркеров: {args.workers}", flush=True)

    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    tmp = Path(tempfile.mkdtemp(prefix="sial_mut_"))
    pool: Queue = Queue()
    for w in range(args.workers):
        dst = tmp / f"w{w}"
        shutil.copytree(ROOT, dst, ignore=COPY_IGNORE)
        pool.put(dst)

    # Санити-проверка: код после ast.unparse без изменений обязан проходить все тесты
    ws = pool.get()
    for mod, src in sources.items():
        (ws / "sial_core" / f"{mod}.py").write_text(ast.unparse(ast.parse(src)), encoding="utf-8")
    base = subprocess.run(TEST_CMD, cwd=ws, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, env=env)
    for mod, src in sources.items():
        (ws / "sial_core" / f"{mod}.py").write_text(src, encoding="utf-8")
    pool.put(ws)
    if base.returncode != 0:
        print("Базовый прогон без мутаций упал — мутационное тестирование невозможно:\n", base.stdout[-3000:])
        shutil.rmtree(tmp, ignore_errors=True)
        return 2

    def run_one(m):
        ws = pool.get()
        target = ws / "sial_core" / f"{m['module']}.py"
        try:
            target.write_text(build_mutant_source(sources[m["module"]], m), encoding="utf-8")
            t0 = time.time()
            try:
                r = subprocess.run(TEST_CMD, cwd=ws, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, env=env)
                status = "KILLED" if r.returncode != 0 else "SURVIVED"
            except subprocess.TimeoutExpired:
                status = "KILLED"  # зависание тоже обнаружено
            m["status"], m["sec"] = status, round(time.time() - t0, 1)
        finally:
            target.write_text(sources[m["module"]], encoding="utf-8")
            pool.put(ws)
        return m

    done = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(run_one, m) for m in all_mutants]
        for f in as_completed(futs):
            m = f.result()
            done += 1
            if m["status"] == "SURVIVED" or done % 50 == 0:
                print(f"[{done}/{len(all_mutants)}] {m['status']:8} {m['module']}.py:{m['line']} {m['kind']}  "
                      f"{original_line(m['module'], m['line'])[:90]}", flush=True)

    shutil.rmtree(tmp, ignore_errors=True)
    killed = [m for m in all_mutants if m["status"] == "KILLED"]
    surv = [m for m in all_mutants if m["status"] == "SURVIVED"]
    score = round(100 * len(killed) / max(1, len(all_mutants)), 1)
    md = ["# Мутационное тестирование sial_core/", "",
          f"Мутантов: **{len(all_mutants)}**, убито: **{len(killed)}**, выжило: **{len(surv)}**, "
          f"mutation score: **{score}%**.", "",
          "| Модуль | Мутантов | Убито | Score |", "|---|---|---|---|"]
    for mod in sources:
        ms = [m for m in all_mutants if m["module"] == mod]
        k = sum(m["status"] == "KILLED" for m in ms)
        md.append(f"| {mod}.py | {len(ms)} | {k} | {round(100 * k / max(1, len(ms)), 1)}% |")
    md += ["", "## Выжившие мутанты", "", "| Модуль:строка | Тип | Исходная строка |", "|---|---|---|"]
    for m in sorted(surv, key=lambda x: (x["module"], x["line"])):
        md.append(f"| {m['module']}.py:{m['line']} | {m['kind']} | `{original_line(m['module'], m['line'])[:110]}` |")
    (ROOT / "tests" / "MUTATION_REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nMUTATION SCORE: {len(killed)}/{len(all_mutants)} ({score}%), выжило {len(surv)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
