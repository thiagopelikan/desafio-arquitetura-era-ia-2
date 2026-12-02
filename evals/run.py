"""Roda a suíte: python3 -m evals.run [--output caminho.json] [--only id1,id2]"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .suite.items import SuiteDefinitionError
from .suite.runner import run_suite


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Suíte de avaliação do assistente Vereda RH")
    parser.add_argument("--output", type=Path, help="caminho extra para o relatório JSON")
    parser.add_argument("--only", help="ids separados por vírgula (depuração; o gate sempre roda tudo)")
    args = parser.parse_args(argv)
    try:
        report = run_suite(args.output, set(args.only.split(",")) if args.only else None)
    except SuiteDefinitionError as exc:
        print(f"suíte inválida: {exc}", file=sys.stderr)
        return 2
    return 0 if report["summary"]["FAIL"] == 0 and report["summary"]["ERROR"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
