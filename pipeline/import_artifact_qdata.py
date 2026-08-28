# -*- coding: utf-8 -*-
"""웹앱 아티팩트의 qdata JSON → 파이프라인 내부 questions.json 변환.

이전 세션에서 만든 60회(2025) 웹앱 아티팩트에 내장된 qdata를 내부
형식으로 되돌려, 법령 검증(verify_law.py)과 계약 빌드(build_contract.py)를
연도 공통으로 돌릴 수 있게 한다.

사용법:
    python3 pipeline/import_artifact_qdata.py \
        --in data/2025/qdata_source.json --year 2025 --out data/2025/questions.json
"""
from __future__ import annotations

import argparse
import json
import os

ROUND_BY_YEAR = {2024: 59, 2025: 60}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in", dest="src", required=True, help="qdata JSON 파일")
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--patches", help="id별 수동 교정 JSON (예: data/2025/patches.json)")
    args = ap.parse_args()

    qdata = json.load(open(args.src, encoding="utf-8"))
    patches = json.load(open(args.patches, encoding="utf-8")) if args.patches else {}
    subjects: dict[str, dict] = {}
    questions = []
    for q in qdata:
        subjects.setdefault(
            q["sl"], {"name": q["su"], "slug": q["sl"], "preamble": None, "count": 0}
        )
        subjects[q["sl"]]["count"] += 1
        questions.append(
            {
                "id": q["id"],
                "subject": q["su"],
                "subject_slug": q["sl"],
                "number": q["n"],
                "stem": q["st"],
                "choices": q["ch"],
                "answer": q["a"],
                "has_table": q.get("tb", False),
                "has_figure": "[그림]" in q["st"],
                "has_formula": "[수식:" in q["st"] or any("[수식:" in c for c in q["ch"]),
                "verified": bool(q.get("rv", False)),
                "verify_note": "",
                "warnings": [],
            }
        )
        patch = patches.get(q["id"])
        if patch:
            warnings = questions[-1]["warnings"] + patch.get("warnings", [])
            questions[-1].update({k: v for k, v in patch.items() if k != "warnings"})
            questions[-1]["warnings"] = warnings

    out = {
        "year": args.year,
        "round": ROUND_BY_YEAR.get(args.year),
        "stage": 1,
        "form": "①형",
        "source_dir": os.path.relpath(args.src),
        "generated_by": "pipeline/import_artifact_qdata.py",
        "subjects": list(subjects.values()),
        "questions": questions,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"[완료] {len(questions)}문항 → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
