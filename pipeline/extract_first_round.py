# -*- coding: utf-8 -*-
"""K-CPA 1차시험 문제 HWP + 확정답안 PDF → 구조화 JSON.

사용법:
    python3 pipeline/extract_first_round.py --year 2024 \
        --src "raw/KCPA_기출문제_2024/01_1차/2024" \
        --out data/2024/questions.json

전제(59회/2024 기준, 이후 연도도 동일 포맷이면 그대로 동작):
  - 문제지: `공식ZIP_압축해제/*<과목>*<연도>.hwp` (①형)
  - 확정답안: `확정답안_<연도>.pdf` (과목별 페이지, ①형/②형 두 열)
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(__file__))
from hwp_text import Line, extract_lines  # noqa: E402

ROUND_BY_YEAR = {2024: 59, 2025: 60}

# 파일명에 들어가는 과목 키워드 → (공식 과목명, 슬러그)
SUBJECTS = [
    ("경영학", "경영학", "business"),
    ("경제원론", "경제원론", "economics"),
    ("상법", "상법", "commercial-law"),
    ("세법", "세법개론", "tax"),
    ("회계학", "회계학", "accounting"),
]

CIRCLED = "①②③④⑤"
_HEADER_WORDS = {"경영학", "경제원론", "상법", "세법", "회계학", "(계속)"}
_HEADER_RE = re.compile(r"^(제\d교시|①형|②형|\d*/\d+)$")
_QSTART_RE = re.compile(r"^(\d{1,2})\s*[.．]\s*(.*)$")
_PASSAGE_RE = re.compile(r"^※\s*(아래|다음)")
_PASSAGE_RANGE_RE = re.compile(r"(\d{1,2})\s*번(?:과|부터|[~∼과와,]|\s*및)\s*(\d{1,2})\s*번")


def _is_header(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    if t in _HEADER_WORDS or _HEADER_RE.match(t):
        return True
    if t.startswith("※ 각 문제의 보기"):  # 표지 지시문
        return True
    return False


def _segments(line: str) -> list[tuple[str | None, str]]:
    """한 줄을 (선지 마커, 텍스트) 조각으로 나눈다. 마커 없으면 [(None, 줄)]."""
    out: list[tuple[str | None, str]] = []
    cur_marker: str | None = None
    cur: list[str] = []
    for ch in line:
        if ch in CIRCLED:
            out.append((cur_marker, "".join(cur)))
            cur_marker, cur = ch, []
        else:
            cur.append(ch)
    out.append((cur_marker, "".join(cur)))
    if out and out[0][0] is None and not out[0][1].strip() and len(out) > 1:
        out = out[1:]
    return out


class Question:
    """문항 하나. 줄을 모아 두었다가 finalize()에서 지문/선지로 나눈다.

    자료 박스 안에서도 ①②③ 열거가 쓰이는 문항(세법 등)이 있으므로,
    문항 안에서 마지막으로 나오는 완전한 ①→⑤ 시퀀스를 선지로 본다.
    """

    def __init__(self, number: int):
        self.number = number
        self.lines: list[Line] = []
        self.stem_lines: list[Line] = []
        self.choices: dict[str, list[str]] = {}
        self.warnings: list[str] = []

    def feed(self, line: Line) -> None:
        self.lines.append(line)

    def _split_point(self) -> tuple[int, int] | None:
        """선지가 시작되는 (줄 idx, 조각 idx)를 찾는다."""
        marks: list[tuple[int, int, str]] = []
        for li, line in enumerate(self.lines):
            for si, (marker, _) in enumerate(_segments(line.text)):
                if marker:
                    marks.append((li, si, marker))
        for k in range(len(marks) - 1, -1, -1):
            if marks[k][2] == "①" and [m[2] for m in marks[k + 1 :]] == ["②", "③", "④", "⑤"]:
                return marks[k][0], marks[k][1]
        if marks:
            self.warnings.append("선지 마커 시퀀스 비정상: " + "".join(m[2] for m in marks))
            for k in range(len(marks)):
                if marks[k][2] == "①":
                    return marks[k][0], marks[k][1]
        return None

    def finalize(self) -> None:
        split = self._split_point()
        current: str | None = None
        for li, line in enumerate(self.lines):
            segs = _segments(line.text)
            if split is None or li < split[0]:
                self.stem_lines.append(line)
                continue
            for si, (marker, text) in enumerate(segs):
                before = li == split[0] and (
                    si < split[1] or (si == split[1] and marker != "①")
                )
                if before:
                    # 분기점 앞 조각은 지문에 되돌린다(마커는 원문 그대로)
                    restored = (marker or "") + text
                    if restored.strip():
                        self.stem_lines.append(Line(restored, line.in_table))
                    continue
                if marker:
                    if marker in self.choices:
                        self.warnings.append(f"선지 {marker} 중복 출현")
                    self.choices.setdefault(marker, [])
                    current = marker
                    if text.strip():
                        self.choices[current].append(text.strip())
                elif current is not None:
                    if text.strip():
                        self.choices[current].append(text.strip())
                else:
                    if text.strip():
                        self.stem_lines.append(Line(text, line.in_table))

    @staticmethod
    def _table_block(lines: list[Line]) -> list[str]:
        """탭 구분 표 줄들을 공백 정렬 텍스트로 변환(2025년 데이터 표기 방식)."""
        rows = [l.text.split("\t") for l in lines]
        ncol = max(len(r) for r in rows)
        widths = [0] * ncol
        for r in rows:
            for i, c in enumerate(r):
                widths[i] = max(widths[i], _disp_width(c.strip()))
        out = []
        for r in rows:
            cells = [c.strip() for c in r]
            padded = [
                c + " " * (widths[i] - _disp_width(c)) for i, c in enumerate(cells)
            ]
            out.append(("    " + "  ".join(padded)).rstrip())
        return out

    def stem_text(self) -> str:
        lines: list[str] = []
        i = 0
        while i < len(self.stem_lines):
            if self.stem_lines[i].in_table:
                j = i
                while j < len(self.stem_lines) and self.stem_lines[j].in_table:
                    j += 1
                lines.extend(self._table_block(self.stem_lines[i:j]))
                i = j
            else:
                t = self.stem_lines[i].text.strip()
                if t:
                    lines.append(t)
                i += 1
        return "\n".join(lines).strip()

    def choice_texts(self) -> list[str]:
        out = []
        for m in CIRCLED:
            parts = self.choices.get(m, [])
            text = " ".join(p for p in parts if p).strip()
            out.append(re.sub(r"\t+", "  ", text))
        return out

    def has_table(self) -> bool:
        return any(l.in_table for l in self.stem_lines)


def _disp_width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def parse_subject(path: str) -> tuple[list[Question], str | None]:
    """과목 HWP 하나를 파싱해 (문항 목록, 과목 공통 지시문)을 돌려준다."""
    lines = [l for l in extract_lines(path) if not _is_header(l.text)]
    questions: list[Question] = []
    preamble: str | None = None
    passage: list[Line] | None = None
    passage_range: tuple[int, int] | None = None
    cur: Question | None = None

    for line in lines:
        stripped = line.text.strip()
        m = _QSTART_RE.match(stripped) if not line.in_table else None
        expected = questions[-1].number + 1 if questions else 1
        if m and int(m.group(1)) == expected:
            cur = Question(int(m.group(1)))
            questions.append(cur)
            if passage is not None and (
                passage_range is None or passage_range[0] <= cur.number <= passage_range[1]
            ):
                cur.stem_lines.append(Line("[공통자료]"))
                cur.stem_lines.extend(passage)
                if passage_range is None or cur.number >= passage_range[1]:
                    # 범위를 모르면 한 문항에만 붙인다(경고로 검수 유도)
                    if passage_range is None:
                        cur.warnings.append("공통자료 적용 범위 불명확")
                    passage = None
                    passage_range = None
            if m.group(2).strip():
                cur.feed(Line(m.group(2), False))
            continue
        if _PASSAGE_RE.match(stripped) and not line.in_table:
            passage = []
            rng = _PASSAGE_RANGE_RE.search(stripped)
            passage_range = (int(rng.group(1)), int(rng.group(2))) if rng else None
            passage.append(line)
            cur = None  # 공통자료 블록 수집 모드
            continue
        if cur is not None:
            cur.feed(line)
        elif passage is not None:
            passage.append(line)
        elif not questions and stripped.startswith("※"):
            preamble = ((preamble + "\n") if preamble else "") + stripped
    for q in questions:
        q.finalize()
    return questions, preamble


def parse_answer_pdf(path: str, form: str = "①") -> dict[str, dict[int, int]]:
    """확정답안 PDF → {과목명: {문항번호: 정답(1~5)}}. form은 책형(① 또는 ②)."""
    import pymupdf

    col = 0 if form == "①" else 1
    answers: dict[str, dict[int, int]] = {}
    doc = pymupdf.open(path)
    for page in doc:
        tokens = page.get_text().split()
        if not tokens:
            continue
        subject = tokens[0].replace("정답", "")
        table: dict[int, int] = {}
        i = 0
        while i < len(tokens) - 2:
            t = tokens[i]
            if (
                t.isdigit()
                and tokens[i + 1] in CIRCLED
                and tokens[i + 2] in CIRCLED
            ):
                table[int(t)] = CIRCLED.index(tokens[i + 1 + col]) + 1
                i += 3
            else:
                i += 1
        if table:
            answers[subject] = table
    return answers


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--year", type=int, required=True)
    ap.add_argument("--src", required=True, help="1차 자료 디렉터리")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    answer_pdf = os.path.join(args.src, f"확정답안_{args.year}.pdf")
    answers = parse_answer_pdf(answer_pdf)
    print(f"[확정답안] {', '.join(f'{s} {len(t)}문항' for s, t in answers.items())}")

    subjects_meta = []
    all_questions = []
    problems = 0
    for key, name, slug in SUBJECTS:
        pattern = os.path.join(args.src, "공식ZIP_압축해제", f"*{key}*{args.year}.hwp")
        matches = glob.glob(pattern)
        if not matches:
            print(f"[경고] {name}: 문제 HWP 없음 ({pattern})")
            continue
        hwp = matches[0]
        questions, preamble = parse_subject(hwp)
        ans_table = answers.get(name, {})
        subjects_meta.append(
            {
                "name": name,
                "slug": slug,
                "question_file": os.path.relpath(hwp),
                "preamble": preamble,
                "count": len(questions),
            }
        )
        for q in questions:
            choices = q.choice_texts()
            warnings = list(q.warnings)
            if len([c for c in choices if c]) != 5:
                warnings.append(f"선지 {len([c for c in choices if c])}개만 추출됨")
            answer = ans_table.get(q.number)
            if answer is None:
                warnings.append("확정답안 없음")
            stem = q.stem_text()
            if len(stem) < 10:
                warnings.append("지문이 비정상적으로 짧음")
            if warnings:
                problems += 1
            all_questions.append(
                {
                    "id": f"{args.year}-1-{slug}-{q.number}",
                    "subject": name,
                    "subject_slug": slug,
                    "number": q.number,
                    "stem": stem,
                    "choices": choices,
                    "answer": answer,
                    "has_table": q.has_table(),
                    "has_figure": "[그림]" in stem,
                    "has_formula": "[수식:" in stem or any("[수식:" in c for c in choices),
                    "verified": False,
                    "verify_note": "",
                    "warnings": warnings,
                }
            )
        n_ans = sum(1 for q in questions if ans_table.get(q.number))
        print(f"[{name}] {len(questions)}문항 추출, 정답 매칭 {n_ans}건")

    out = {
        "year": args.year,
        "round": ROUND_BY_YEAR.get(args.year),
        "stage": 1,
        "form": "①형",
        "source_dir": os.path.relpath(args.src),
        "generated_by": "pipeline/extract_first_round.py",
        "subjects": subjects_meta,
        "questions": all_questions,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"[완료] {len(all_questions)}문항 → {args.out} (검수 필요 {problems}문항)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
