# -*- coding: utf-8 -*-
"""내부 questions.json → 웹앱용 qdata(data-contract) JSON 변환.

계약 형식(웹앱 아티팩트 `<script id="qdata">`가 읽는 스키마):
    [{ "id": "<연도>-<차수>-<slug>-<번호>",
       "su": 과목명, "sl": 과목 슬러그, "n": 문항번호,
       "st": 지문(개행 포함, 표는 공백 정렬 텍스트, 공통자료는 "[공통자료]" 줄),
       "ch": [선지 5개], "a": 정답(1~5),
       "tb": 표 포함 여부, "rv": 원문 검증 여부 }, ...]

사용법:
    python3 pipeline/build_contract.py data/2024/questions.json data/2025/questions.json \
        --out-dir data/contract
    # → qdata_<연도>.json (연도별) + qdata_all.json (통합) + 검증 요약
"""
from __future__ import annotations

import argparse
import json
import os
import sys

SCHEMA_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "contract", "qdata.schema.json")

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "KCPA 1차 웹앱 qdata",
    "type": "array",
    "items": {
        "type": "object",
        "required": ["id", "su", "sl", "n", "st", "ch", "a", "tb", "rv"],
        "additionalProperties": False,
        "properties": {
            "id": {"type": "string", "pattern": r"^\d{4}-\d-[a-z-]+-\d{1,2}$"},
            "su": {"type": "string", "minLength": 1},
            "sl": {"type": "string", "pattern": r"^[a-z-]+$"},
            "n": {"type": "integer", "minimum": 1},
            "st": {"type": "string", "minLength": 5},
            "ch": {
                "type": "array",
                "minItems": 5,
                "maxItems": 5,
                "items": {"type": "string", "minLength": 1},
            },
            "a": {"type": "integer", "minimum": 1, "maximum": 5},
            "tb": {"type": "boolean"},
            "rv": {"type": "boolean"},
        },
    },
}


def to_contract(q: dict) -> dict:
    return {
        "id": q["id"],
        "su": q["subject"],
        "sl": q["subject_slug"],
        "n": q["number"],
        "st": q["stem"],
        "ch": q["choices"],
        "a": q["answer"],
        "tb": bool(q["has_table"]),
        "rv": bool(q["verified"]),
    }


def validate(items: list[dict]) -> list[str]:
    """jsonschema 의존성 없이 계약 스키마의 핵심 제약을 직접 검사한다."""
    import re

    errors = []
    seen = set()
    props = SCHEMA["items"]["properties"]
    for q in items:
        qid = q.get("id", "<no id>")
        for k in SCHEMA["items"]["required"]:
            if k not in q:
                errors.append(f"{qid}: 필드 누락 {k}")
        for k in q:
            if k not in props:
                errors.append(f"{qid}: 스키마 외 필드 {k}")
        if not re.match(props["id"]["pattern"], str(q.get("id", ""))):
            errors.append(f"{qid}: id 형식 오류")
        if q.get("id") in seen:
            errors.append(f"{qid}: id 중복")
        seen.add(q.get("id"))
        if not isinstance(q.get("n"), int) or q["n"] < 1:
            errors.append(f"{qid}: n 오류")
        if not isinstance(q.get("st"), str) or len(q["st"]) < 5:
            errors.append(f"{qid}: st 오류")
        ch = q.get("ch")
        if not isinstance(ch, list) or len(ch) != 5 or any(
            not isinstance(c, str) or not c for c in ch
        ):
            errors.append(f"{qid}: ch는 비어있지 않은 문자열 5개여야 함")
        if q.get("a") not in (1, 2, 3, 4, 5):
            errors.append(f"{qid}: a는 1~5여야 함")
        for k in ("tb", "rv"):
            if not isinstance(q.get(k), bool):
                errors.append(f"{qid}: {k}는 boolean이어야 함")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("inputs", nargs="+", help="questions.json 경로들")
    ap.add_argument("--out-dir", default="data/contract")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    with open(SCHEMA_PATH, "w", encoding="utf-8") as f:
        json.dump(SCHEMA, f, ensure_ascii=False, indent=1)

    combined: list[dict] = []
    failed = False
    for path in args.inputs:
        data = json.load(open(path, encoding="utf-8"))
        year = data["year"]
        items = [to_contract(q) for q in data["questions"]]
        items.sort(key=lambda q: (q["sl"], q["n"]))
        errors = validate(items)
        if errors:
            failed = True
            print(f"[{year}] 검증 실패 {len(errors)}건:")
            for e in errors[:20]:
                print("  -", e)
            continue
        out = os.path.join(args.out_dir, f"qdata_{year}.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, separators=(",", ":"))
        n_rv = sum(q["rv"] for q in items)
        print(f"[{year}] {len(items)}문항 → {out} (rv=true {n_rv}, tb=true {sum(q['tb'] for q in items)})")
        combined.extend(items)

    if combined and not failed:
        out = os.path.join(args.out_dir, "qdata_all.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(combined, f, ensure_ascii=False, separators=(",", ":"))
        print(f"[통합] {len(combined)}문항 → {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
