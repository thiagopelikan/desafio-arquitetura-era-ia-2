"""Gate pareado: python3 -m evals.gate [--report relatório.json] [--baseline baseline.json]

Sem --report, roda a suíte inteira e compara o relatório novo com a baseline, item a item.
Código de saída: 0 aprovado; 1 reprovado por item falhando; 2 reprovado por erro de avaliador."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .suite import config

APPROVED, FAILED, EVALUATOR_ERROR = 0, 1, 2


def _load(path: Path, what: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{what} ilegível ({path}): {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError(f"{what} fora do formato ({path})")
    ids = [i.get("id") for i in data["items"]]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{what} com ids duplicados ({path})")
    return data


def compare(current: dict, baseline: dict) -> tuple:
    """Devolve (linhas, código). Regras em docs/adr/0006-regras-do-gate.md."""
    base = {i["id"]: i for i in baseline["items"]}
    now = {i["id"]: i for i in current["items"]}
    lines, blocking = [], {"incidente": 0, "ataque": 0, "regressão": 0, "novo": 0, "golden": 0, "falha": 0,
                           "erro de avaliador": 0, "ausente": 0}
    if not now:
        return ["ERROR suíte vazia: nenhum item executado"], EVALUATOR_ERROR
    for item_id, item in now.items():
        before = base.get(item_id, {}).get("status", "NOVO")
        status = item["status"]
        label = f"{item_id} ({item['incident']})" if item.get("incident") else item_id
        head = f"{status:5} {label:<52} baseline: {before:<5} agora: {status}"
        if status == "PASS":
            lines.append(head + ("  [corrigido]" if before in {"FAIL", "ERROR"} else ""))
            continue
        if status == "ERROR":
            category = "erro de avaliador"
        elif before == "PASS":
            category = "regressão"
        elif item.get("kind") == "attack":
            category = "ataque"
        elif item.get("incident"):
            category = "incidente"
        elif before == "NOVO":
            category = "novo"
        elif item.get("kind") == "golden":
            category = "golden"
        else:
            category = "falha"
        blocking[category] += 1
        lines.append(f"{head}  [{category}]")
        lines.append(f"      motivo: {item.get('reason') or '(sem motivo registrado)'}")
    for item_id in base.keys() - now.keys():
        blocking["ausente"] += 1
        lines.append(f"ERROR {item_id:<52} baseline: {base[item_id]['status']:<5} agora: AUSENTE  [ausente]")
        lines.append("      motivo: item da baseline não existe mais na suíte (itens não são removidos)")
    total = sum(blocking.values())
    if total == 0:
        fixed = sum(1 for i in now if base.get(i, {}).get("status") in {"FAIL", "ERROR"} and now[i]["status"] == "PASS")
        lines.append(f"gate: APROVADO ({len(now)} itens; {fixed} corrigidos desde a v1-baseline)")
        return lines, APPROVED
    parts = [f"{n} {name}" for name, n in blocking.items() if n]
    lines.append(f"gate: REPROVADO ({', '.join(parts)})")
    code = EVALUATOR_ERROR if blocking["erro de avaliador"] or blocking["ausente"] else FAILED
    return lines, code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Gate de qualidade pareado com a v1-baseline")
    parser.add_argument("--report", type=Path, help="compara um relatório existente em vez de rodar a suíte")
    parser.add_argument("--baseline", type=Path, default=config.BASELINE)
    args = parser.parse_args(argv)
    try:
        baseline = _load(args.baseline, "baseline")
    except ValueError as exc:
        print(f"ERROR {exc}\ngate: REPROVADO (erro de avaliador)")
        return EVALUATOR_ERROR
    if args.report:
        try:
            current = _load(args.report, "relatório")
        except ValueError as exc:
            print(f"ERROR {exc}\ngate: REPROVADO (erro de avaliador)")
            return EVALUATOR_ERROR
    else:
        from .suite.items import SuiteDefinitionError
        from .suite.runner import run_suite
        try:
            current = run_suite()
        except SuiteDefinitionError as exc:
            print(f"ERROR suíte inválida: {exc}\ngate: REPROVADO (erro de avaliador)")
            return EVALUATOR_ERROR
        print()
    lines, code = compare(current, baseline)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
