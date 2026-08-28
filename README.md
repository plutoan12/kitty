# K-CPA 기출문제 데이터 파이프라인

공인회계사(K-CPA) 1차시험 기출문제를 구조화하고, 국가법령정보센터 원문으로
검증하고, 웹앱용 JSON(data-contract)으로 변환하는 파이프라인.

- **2025년(60회)**: 이전 세션의 웹앱 아티팩트("회계사 기출 60회")에 내장된
  qdata 194문항을 소스로 가져옴 (`data/2025/qdata_source.json`)
- **2024년(59회)**: 금융감독원 공식 HWP/PDF 원본에서 추출한 210문항
  (`raw/KCPA_기출문제_2024/`)

## 데이터 흐름

```
raw/…/*.hwp + 확정답안.pdf ──(1) extract_first_round.py──▶ data/<년>/questions.json
아티팩트 qdata ──────────── import_artifact_qdata.py ──▶ (내부 형식, 위와 동일)
data/<년>/questions.json ──(2) verify_law.py ──▶ reports/law_verify_<년>.{md,json}
                                └─ --apply 시 verified 플래그 갱신
data/<년>/questions.json ──(3) build_contract.py ──▶ data/contract/qdata_<년>.json
                                                     data/contract/qdata_all.json
```

## (1) 원본 추출 — 새 연도 추가 방법

연도별 자료 zip을 `raw/` 아래에 풀고 실행한다:

```bash
pip install olefile pymupdf
python3 pipeline/extract_first_round.py --year 2024 \
    --src "raw/KCPA_기출문제_2024/01_1차/2024" --out data/2024/questions.json
```

- `pipeline/hwp_text.py`: 자체 구현 HWP v5 추출기. 표는 행/열 구조를
  복원해 탭 구분으로, 수식(EQEDIT)은 `[수식: …]`으로 앵커 위치에 인라인,
  그림·도형은 `[그림]` 자리표시자로 남긴다.
- 자료 박스 안에 ①②③ 열거가 있는 문항(세법 등)은 "마지막의 완전한
  ①→⑤ 시퀀스"를 선지로 인식한다.
- 확정답안 PDF에서 ①형 기준 정답을 매칭한다.
- `※ 아래/다음 자료를 이용하여 N번과 M번에…` 블록은 해당 문항들의 지문에
  `[공통자료]` 접두로 부착한다(웹앱 렌더러 규약).

## (2) 법령 원문 일괄 검증 (verified=N 선지)

```bash
# https://open.law.go.kr 에서 발급받은 Open API ID(이메일 ID)
LAWGO_OC=<오픈API ID> python3 pipeline/verify_law.py \
    data/2024/questions.json data/2025/questions.json
# 리포트 검토 후, 보수적 자동 기준(모든 선지 strong 매칭)만 반영하려면:
LAWGO_OC=… python3 pipeline/verify_law.py … --apply
```

- 대상: `verified=false` 문항(기본: 상법/기업법·세법 과목, `--subjects`로 조정,
  `--all`로 전체 재대조).
- 선지별로 관련 법령(과목 기본 목록 + 지문의 「법령명」 인용)의 조문과
  2-gram 포함률로 대조해 최적 조문·유사도·원문 발췌를 리포트로 만든다.
- **유사도는 정답 판정이 아니다.** 틀린 선지는 원문을 비튼 것이므로 낮은
  유사도 항목일수록 발췌와 사람이 대조해야 한다. 리포트(md)가 그 검토
  세션용 자료다.
- 주의: 개발 샌드박스 프록시는 law.go.kr을 차단하므로 이 스크립트는 로컬
  등 law.go.kr이 열린 환경에서 실행한다. 법령 본문은 `.cache/law/`에
  캐시된다.

## (3) 웹앱 data-contract 변환

```bash
python3 pipeline/build_contract.py \
    data/2024/questions.json data/2025/questions.json --out-dir data/contract
```

웹앱 아티팩트의 `<script id="qdata">`가 읽는 스키마(`data/contract/qdata.schema.json`):

| 키 | 의미 |
|----|------|
| `id` | `<연도>-<차수>-<과목슬러그>-<번호>` |
| `su` / `sl` | 과목명 / 슬러그 (business, economics, commercial-law, tax, accounting) |
| `n` | 문항 번호 |
| `st` | 지문. 표는 공백 정렬 텍스트, 공통자료는 `[공통자료]` 줄로 시작 |
| `ch` | 선지 5개 |
| `a` | 정답 1~5 |
| `tb` | 표 포함 여부(웹앱이 `<pre>` 렌더링에 사용) |
| `rv` | 원문 검증 완료 여부 |

빌더가 스키마 핵심 제약(선지 5개, 정답 1~5, id 유일성 등)을 검사하고
위반 시 실패한다. 2025 소스 qdata와의 라운드트립은 패치 1건을 제외하고
완전 일치함을 확인했다.

## 알려진 이슈 / 검수 포인트

- `2025-1-accounting-10`: 원본 아티팩트에서 지문이 "것은?"으로 잘려 있어
  `data/2025/patches.json`으로 보수적으로 복원함. 60회 원본으로 확인 필요.
- `2024-1-economics-21`, `2024-1-economics-31`: 그래프(벡터 드로잉) 문항.
  텍스트로 옮길 수 없어 `[그림]` 자리표시자만 있음(`has_figure=true`).
- 2024년 문항은 전부 `verified=false`로 시작한다. (2)의 리포트 검토
  세션에서 확정할 것.
- 이용 주의: `raw/KCPA_기출문제_2024/README.md`의 저작권 안내 참조
  (공개 서비스 결합 시 금융감독원 등의 이용허락 필요).
