# -*- coding: utf-8 -*-
"""최소 HWP v5 텍스트 추출기 (표 구조 인식).

pyhwp가 이 환경에서 빌드되지 않아 직접 구현했다. OLE 컨테이너의
BodyText/Section* 스트림을 zlib으로 풀고 레코드 헤더의 level로 레코드
트리를 복원한 뒤, 문단(PARA_TEXT)·표(TABLE/LIST_HEADER)·수식(EQEDIT)·
그림(SHAPE_COMPONENT_PICTURE)을 문서 순서대로 텍스트화한다.

출력 단위는 Line(text, in_table):
  - 표는 행 단위로 한 줄, 셀은 탭(\t)으로 구분한다.
  - 그림만 있는 개체는 "[그림]" 자리표시자로 남긴다.
  - 수식은 "[수식: <script>]" 로 남긴다.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

import olefile

TAG_PARA_HEADER = 66
TAG_PARA_TEXT = 67
TAG_CTRL_HEADER = 71
TAG_LIST_HEADER = 72
TAG_TABLE = 77
TAG_PICTURE = 85
TAG_EQEDIT = 88
# 그림으로 취급할 도형 계열 태그(SHAPE_COMPONENT_*)
_FIGURE_TAGS = {76, 78, 79, 80, 81, 82, 83, 84, 85, 86}

# 확장 제어문자(개체 앵커 등)와 인라인 제어문자: 모두 8 WCHAR(16바이트) 크기
_EXTENDED_CTRL = {1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23}
_INLINE_CTRL = {4, 5, 6, 7, 8, 9, 19, 20}


@dataclass
class Rec:
    tag: int
    level: int
    payload: bytes
    children: list["Rec"] = field(default_factory=list)


@dataclass
class Line:
    text: str
    in_table: bool = False


def _records(data: bytes) -> list[Rec]:
    recs: list[Rec] = []
    i = 0
    n = len(data)
    while i + 4 <= n:
        (hdr,) = struct.unpack_from("<I", data, i)
        i += 4
        tag = hdr & 0x3FF
        level = (hdr >> 10) & 0x3FF
        size = (hdr >> 20) & 0xFFF
        if size == 0xFFF:
            (size,) = struct.unpack_from("<I", data, i)
            i += 4
        recs.append(Rec(tag, level, data[i : i + size]))
        i += size
    return recs


def _build_tree(recs: list[Rec]) -> list[Rec]:
    roots: list[Rec] = []
    stack: list[Rec] = []
    for r in recs:
        while stack and stack[-1].level >= r.level:
            stack.pop()
        if stack:
            stack[-1].children.append(r)
        else:
            roots.append(r)
        stack.append(r)
    return roots


def _decode_para_text(chunk: bytes) -> str:
    buf: list[str] = []
    j = 0
    n = len(chunk)
    while j + 1 < n:
        (c,) = struct.unpack_from("<H", chunk, j)
        if c in _EXTENDED_CTRL:
            # 개체 앵커: 자리표시자를 남겨 두고 트리 쪽(CTRL_HEADER) 내용과
            # 순서대로 짝지어 인라인 복원한다.
            buf.append("￼")
            j += 16
        elif c in _INLINE_CTRL:
            if c == 9:
                buf.append("\t")
            j += 16
        elif c in (10, 13):
            buf.append("\n")
            j += 2
        elif c < 32:
            j += 2
        else:
            buf.append(chr(c))
            j += 2
    return "".join(buf)


def _eq_script(payload: bytes) -> str:
    # EQEDIT: UINT32 속성 + WCHAR 수 UINT16 + UTF-16LE 스크립트
    try:
        (ln,) = struct.unpack_from("<H", payload, 4)
        return payload[6 : 6 + ln * 2].decode("utf-16-le", "ignore")
    except (struct.error, IndexError):
        return ""


def _has_tag(rec: Rec, tag: int) -> bool:
    if rec.tag == tag:
        return True
    return any(_has_tag(c, tag) for c in rec.children)


def _cell_addr(payload: bytes) -> tuple[int, int] | None:
    """표 셀 LIST_HEADER에서 (row, col)을 읽는다. 실패 시 None.

    관측된 레이아웃: 문단 수 UINT32, 속성 UINT32, col UINT16, row UINT16.
    """
    try:
        col, row = struct.unpack_from("<HH", payload, 8)
        if col < 256 and row < 256:
            return row, col
    except struct.error:
        pass
    return None


def _para_lines(para: Rec) -> list[Line]:
    """PARA_HEADER 노드 하나를 줄 목록으로 렌더링한다.

    문단 텍스트의 개체 앵커(￼)를 CTRL_HEADER 자식과 순서대로 짝지어,
    한 줄짜리 개체(수식 등)는 앵커 위치에 인라인으로 되살리고
    여러 줄짜리 개체(표 등)는 문단 뒤에 붙인다.
    """
    text = "".join(
        _decode_para_text(c.payload) for c in para.children if c.tag == TAG_PARA_TEXT
    )
    renders: list[list[Line]] = []
    for c in para.children:
        if c.tag == TAG_CTRL_HEADER:
            renders.append(_ctrl_lines(c))
        elif c.tag == TAG_EQEDIT:
            script = _eq_script(c.payload).strip()
            renders.append([Line(f"[수식: {script}]")] if script else [])

    after: list[Line] = []
    if text.count("￼") == len(renders):
        parts = text.split("￼")
        rebuilt = [parts[0]]
        for part, render in zip(parts[1:], renders):
            if len(render) == 1 and "\t" not in render[0].text and not render[0].in_table:
                rebuilt.append(render[0].text.strip())
            else:
                after.extend(render)
            rebuilt.append(part)
        text = "".join(rebuilt)
    else:  # 짝이 안 맞으면 전부 문단 뒤에 붙인다
        text = text.replace("￼", "")
        for render in renders:
            after.extend(render)

    lines: list[Line] = []
    for ln in text.split("\n"):
        if ln.strip():
            lines.append(Line(ln))
    lines.extend(after)
    return lines


def _ctrl_lines(ctrl: Rec) -> list[Line]:
    """CTRL_HEADER(표·글상자·그림 등) 노드를 렌더링한다."""
    is_table = any(c.tag == TAG_TABLE for c in ctrl.children)
    # 셀 문단(PARA_HEADER)은 LIST_HEADER의 자식이 아니라 형제로 나오므로
    # 순서대로 훑으며 "현재 셀"에 붙인다.
    cells: list[tuple[tuple[int, int] | None, list[Line]]] = []
    extra: list[Line] = []
    current: list[Line] | None = None
    for child in ctrl.children:
        if child.tag == TAG_LIST_HEADER:
            addr = _cell_addr(child.payload) if is_table else None
            current = []
            cells.append((addr, current))
            for p in child.children:
                if p.tag == TAG_PARA_HEADER:
                    current.extend(_para_lines(p))
        elif child.tag == TAG_PARA_HEADER:
            (current if current is not None else extra).extend(_para_lines(child))
        elif child.tag == TAG_CTRL_HEADER:
            (current if current is not None else extra).extend(_ctrl_lines(child))
        elif child.tag == TAG_EQEDIT:
            script = _eq_script(child.payload).strip()
            if script:
                (current if current is not None else extra).append(
                    Line(f"[수식: {script}]")
                )

    lines: list[Line] = []
    if is_table and cells and all(a is not None for a, _ in cells):
        rows: dict[int, dict[int, str]] = {}
        for (row, col), content in cells:  # type: ignore[misc]
            cell_text = " ".join(l.text.strip() for l in content if l.text.strip())
            rows.setdefault(row, {})[col] = cell_text
        for row in sorted(rows):
            cols = rows[row]
            lines.append(
                Line("\t".join(cols[c] for c in sorted(cols)), in_table=True)
            )
    else:
        for _, content in cells:
            for l in content:
                lines.append(Line(l.text, in_table=is_table or l.in_table))
    lines.extend(extra)
    if not lines and any(_has_tag(ctrl, t) for t in _FIGURE_TAGS):
        lines.append(Line("[그림]"))
    return lines


def extract_lines(path: str) -> list[Line]:
    """HWP 파일 본문을 문서 순서대로 줄 목록으로 반환한다."""
    ole = olefile.OleFileIO(path)
    try:
        header = ole.openstream("FileHeader").read()
        if header[:17] != b"HWP Document File":
            raise ValueError(f"HWP v5 파일이 아님: {path}")
        compressed = header[36] & 1
        sections = sorted(
            (e for e in ole.listdir() if e[0] == "BodyText"),
            key=lambda e: int(e[1].replace("Section", "")),
        )
        lines: list[Line] = []
        for entry in sections:
            data = ole.openstream(entry).read()
            if compressed:
                data = zlib.decompress(data, -15)
            for root in _build_tree(_records(data)):
                if root.tag == TAG_PARA_HEADER:
                    lines.extend(_para_lines(root))
        return lines
    finally:
        ole.close()


def extract_text(path: str) -> str:
    return "\n".join(l.text for l in extract_lines(path))


if __name__ == "__main__":
    import sys

    print(extract_text(sys.argv[1]))
