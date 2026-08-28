# -*- coding: utf-8 -*-
"""verified=N 문항을 국가법령정보센터(law.go.kr) 원문과 일괄 대조.

각 문항의 선지를 관련 법령의 조문과 n-gram 유사도로 대조해, 선지별
최적 조문·유사도·원문 발췌를 담은 검토 리포트(md + json)를 만든다.
리포트를 사람이 훑으며 확정하는 것이 기본 흐름이고, --apply 를 주면
"모든 선지가 조문과 강하게 일치"하는 보수적 기준을 통과한 문항만
questions.json 의 verified 플래그를 true 로 갱신한다.

주의:
  - 법제처 Open API(OC 키) 필요: https://open.law.go.kr 에서 이메일 ID로
    신청 후 환경변수 LAWGO_OC 로 지정한다. (기본값: 계정 이메일 ID)
  - 이 API는 개발 샌드박스의 프록시에서 차단될 수 있다. 그 경우 로컬
    환경(또는 law.go.kr 이 허용된 네트워크 정책의 세션)에서 실행할 것.
  - 유사도 일치는 "선지가 조문 원문에 근거함"의 확인이지 정답 판정이
    아니다. 틀린 선지는 의도적으로 원문을 비튼 것이므로, 낮은 유사도
    항목이야말로 사람이 원문 발췌와 대조해서 봐야 한다.

사용법:
    LAWGO_OC=<오픈API ID> python3 pipeline/verify_law.py \
        data/2024/questions.json data/2025/questions.json
    # 리포트: reports/law_verify_<year>.md / .json
    # 플래그 반영: --apply
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

API_BASE = "https://www.law.go.kr/DRF"
CACHE_DIR = os.path.join(os.path.dirname(__file__), "..", ".cache", "law")

# 과목별 기본 대조 법령
SUBJECT_LAWS = {
    "commercial-law": ["상법", "어음법", "수표법"],
    "tax": [
        "국세기본법",
        "국세징수법",
        "법인세법",
        "소득세법",
        "부가가치세법",
        "상속세 및 증여세법",
        "국제조세조정에 관한 법률",
        "조세특례제한법",
    ],
}

STRONG = 0.55
WEAK = 0.35


def _as_list(v):
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "kcpa-pipeline/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def fetch_law(name: str, oc: str) -> dict | None:
    """법령명으로 현행 법령 본문(JSON)을 가져온다. 캐시 사용."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache = os.path.join(CACHE_DIR, f"{name}.json")
    if os.path.exists(cache):
        return json.load(open(cache, encoding="utf-8"))
    try:
        q = urllib.parse.urlencode(
            {"OC": oc, "target": "law", "type": "JSON", "query": name, "display": 20}
        )
        search = json.loads(_fetch(f"{API_BASE}/lawSearch.do?{q}"))
        laws = _as_list(search.get("LawSearch", {}).get("law"))
        cur = next(
            (
                l
                for l in laws
                if l.get("법령명한글", "").replace(" ", "") == name.replace(" ", "")
                and l.get("현행연혁코드") == "현행"
            ),
            None,
        )
        if cur is None:
            print(f"  [경고] 법령 검색 실패: {name}")
            return None
        mst = cur["법령일련번호"]
        q = urllib.parse.urlencode({"OC": oc, "target": "law", "type": "JSON", "MST": mst})
        body = json.loads(_fetch(f"{API_BASE}/lawService.do?{q}"))
        json.dump(body, open(cache, "w", encoding="utf-8"), ensure_ascii=False)
        time.sleep(0.3)  # API 예의
        return body
    except Exception as e:  # noqa: BLE001 - 네트워크/포맷 문제는 보고만 하고 계속
        print(f"  [경고] {name} 가져오기 실패: {e}")
        return None


def articles_of(law_body: dict, law_name: str) -> list[dict]:
    """법령 본문 JSON → [{ref, text}] 조문 목록으로 평탄화."""
    out = []
    units = _as_list(law_body.get("법령", {}).get("조문", {}).get("조문단위"))
    for u in units:
        if u.get("조문여부") != "조문":
            continue
        parts = [str(u.get("조문내용", ""))]
        for hang in _as_list(u.get("항")):
            parts.append(str(hang.get("항내용", "")))
            for ho in _as_list(hang.get("호")):
                parts.append(str(ho.get("호내용", "")))
                for mok in _as_list(ho.get("목")):
                    parts.append(str(mok.get("목내용", "")))
        text = "\n".join(p.strip() for p in parts if p and p.strip())
        num = u.get("조문번호", "?")
        branch = u.get("조문가지번호")
        ref = f"{law_name} 제{num}조" + (f"의{branch}" if branch and str(branch) != "0" else "")
        title = re.match(r"^제\d+조(?:의\d+)?\s*\(([^)]*)\)", text)
        if title:
            ref += f"({title.group(1)})"
        out.append({"ref": ref, "text": text})
    return out


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"[\W_]+", "", s)


def _grams(s: str, n: int = 2) -> set[str]:
    return {s[i : i + n] for i in range(len(s) - n + 1)}


def best_match(choice: str, articles: list[tuple[set[str], dict]]) -> tuple[float, dict | None]:
    g = _grams(_norm(choice))
    if not g:
        return 0.0, None
    best, best_art = 0.0, None
    for art_grams, art in articles:
        score = len(g & art_grams) / len(g)
        if score > best:
            best, best_art = score, art
    return best, best_art


def cited_laws(text: str) -> list[str]:
    """지문/선지에 「법령명」 형태로 인용된 법령명을 뽑는다."""
    return [m.replace(" ", " ") for m in re.findall(r"「([^」]{2,30})」", text)]


def verify_file(path: str, oc: str, subjects: list[str], only_unverified: bool,
                apply_flags: bool, out_dir: str) -> None:
    data = json.load(open(path, encoding="utf-8"))
    year = data["year"]
    targets = [
        q
        for q in data["questions"]
        if q["subject_slug"] in subjects and (not only_unverified or not q["verified"])
    ]
    print(f"[{year}] 대상 {len(targets)}문항 (과목: {', '.join(subjects)})")

    # 필요한 법령 수집(과목 기본 + 지문 인용)
    law_names: set[str] = set()
    for q in targets:
        law_names.update(SUBJECT_LAWS.get(q["subject_slug"], []))
        law_names.update(cited_laws(q["stem"] + " " + " ".join(q["choices"])))
    law_arts: dict[str, list[dict]] = {}
    for name in sorted(law_names):
        body = fetch_law(name, oc)
        if body:
            arts = articles_of(body, name)
            if arts:
                law_arts[name] = arts
                print(f"  [법령] {name}: {len(arts)}개 조문")

    report = []
    applied = 0
    for q in targets:
        cand_names = list(SUBJECT_LAWS.get(q["subject_slug"], []))
        cand_names += [n for n in cited_laws(q["stem"]) if n in law_arts]
        arts = [
            (_grams(_norm(a["text"])), a)
            for n in dict.fromkeys(cand_names)
            for a in law_arts.get(n, [])
        ]
        rows = []
        for i, ch in enumerate(q["choices"], 1):
            score, art = best_match(ch, arts) if arts else (0.0, None)
            level = "strong" if score >= STRONG else "weak" if score >= WEAK else "none"
            rows.append(
                {
                    "choice": i,
                    "text": ch,
                    "score": round(score, 3),
                    "level": level,
                    "article": art["ref"] if art else None,
                    "excerpt": (art["text"][:400] if art else None),
                }
            )
        all_strong = bool(rows) and all(r["level"] == "strong" for r in rows)
        report.append(
            {
                "id": q["id"],
                "number": q["number"],
                "subject": q["subject"],
                "answer": q["answer"],
                "auto_pass": all_strong,
                "choices": rows,
            }
        )
        if apply_flags and all_strong:
            q["verified"] = True
            refs = sorted({r["article"] for r in rows if r["article"]})
            q["verify_note"] = "law.go.kr 원문 대조(자동): " + "; ".join(refs)
            applied += 1

    os.makedirs(out_dir, exist_ok=True)
    jpath = os.path.join(out_dir, f"law_verify_{year}.json")
    json.dump(report, open(jpath, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    mpath = os.path.join(out_dir, f"law_verify_{year}.md")
    with open(mpath, "w", encoding="utf-8") as f:
        f.write(f"# {year}년 법령 원문 대조 리포트\n\n")
        f.write(f"- 대상 {len(report)}문항, 자동 통과(모든 선지 strong) {sum(r['auto_pass'] for r in report)}문항\n")
        f.write(f"- 기준: strong ≥ {STRONG}, weak ≥ {WEAK} (2-gram 포함률)\n\n")
        for r in report:
            f.write(f"## {r['id']} (정답 ⃝{r['answer']}) {'✅ auto' if r['auto_pass'] else '🔎 검토 필요'}\n\n")
            for c in r["choices"]:
                mark = {"strong": "✓", "weak": "△", "none": "✗"}[c["level"]]
                f.write(f"- **{c['choice']}번 [{mark} {c['score']}]** {c['text'][:120]}\n")
                if c["article"]:
                    f.write(f"  - {c['article']}: {c['excerpt'][:200]}…\n")
            f.write("\n")
    print(f"[{year}] 리포트: {mpath}")

    if apply_flags:
        json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"[{year}] verified=true 반영 {applied}문항 → {path}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="questions.json 경로들")
    ap.add_argument("--subjects", default="commercial-law,tax",
                    help="대조할 과목 슬러그(쉼표 구분). 기본: 법령 기반 과목")
    ap.add_argument("--all", action="store_true", help="verified=true 문항도 다시 대조")
    ap.add_argument("--apply", action="store_true", help="자동 통과 문항의 verified 플래그 갱신")
    ap.add_argument("--out-dir", default="reports")
    args = ap.parse_args()

    oc = os.environ.get("LAWGO_OC", "203gongsang")
    subjects = [s.strip() for s in args.subjects.split(",") if s.strip()]
    for path in args.inputs:
        verify_file(path, oc, subjects, not args.all, args.apply, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
