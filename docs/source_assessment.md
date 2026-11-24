# INFORMS 2026 프로그램북 HTML 조사

2026년 11월 22일(한국 시각)에 받은 [MiraSmart 프로그램북](https://submissions.mirasmart.com/InformsAnnual2026/Publication/ProgramBook.aspx)을 첫 적재의 기준으로 사용한다. [원본 HTML](../data/raw/program/informs_2026_program_20261121T175658225Z.html)과 [수집 기록](../data/raw/program/informs_2026_program_20261121T175658225Z.json)을 함께 보관한다. PDF는 독립적으로 표본을 대조하는 데 사용한다.

## 원본에서 확인한 구조

| HTML 요소 | 이 스냅샷에서 확인한 값 | 적재 시 해석 |
|---|---:|---|
| `EventNumber`와 `EventTitle` | 각각 1,114개 | 같은 시간대 컨테이너 안에서 다음 `EventNumber`가 나오면 새 세션이 시작한다. |
| 영문 두 글자와 숫자로 구성된 코드 | 1,084개 | 이 스냅샷 안에서는 모두 고유하다. |
| 이외의 문자 표기 / 빈 표기 | 17개 / 13개 | 요일별 기조강연, 포스터, 워크숍 등을 포함한다. 코드가 없는 원본 세션도 보존한다. |
| `SubmissionTitle`과 `AuthorBlock` | 각각 5,082개 | 세션에 붙은 항목 수다. 패널 역할과 포스터도 포함한다. |

시간대는 상위 블록의 첫 행에서 읽는다. 방은 `EventNumber` 다음 행에, 세션 제목은 `EventTitle`에 있다. 검증 표본에서는 발표 제목 바로 뒤에 저자 블록이 있고, 다음 블록에 초록이 있다. 저자 블록의 굵은 부분에 이름과 소속이 같이 들어갈 수 있다. 원문과 순서를 보존하고, 굵은 서식만으로 발표자 신분을 확정하지 않는다.

## 키와 상태에 영향을 주는 사례

- `Sunday Keynote`, `Monday Keynote`, `Tuesday Keynote`가 각각 세 번 쓰였다. 각 요일의 세 건은 동시에 다른 방에서 열리는 별개 세션이다. 같은 스냅샷 재처리에는 소스 해시와 세션 등장 순서로 원문을 다시 찾을 수 있다. 다른 스냅샷과 연결할 때는 등장 순서가 바뀔 수 있으므로 별도로 대조해야 한다.
- `SA08`의 다섯 항목은 사회자 겸 패널 1명과 패널 4명이다. `SA01`과 `SA09`는 각각 일반 발표 네 건이다. PDF 4–6쪽과 14–16쪽에서도 세 세션의 구성과 경계를 확인했다.
- `SA59` 2번 발표에는 HTML에 `***No Show***`가 있고 PDF 92쪽에는 상태 표기가 없다. 5번 발표의 `***Late Cancellation***`은 HTML과 PDF 93쪽 양쪽에 있다. 첫 적재에서는 HTML 원문을 보존하고 불참과 취소를 구분한다. 전체 HTML에는 `No SHow`, `Late Cancelation`, `Late Cancellatinon` 같은 변형도 있다.

[표본 기대값](../tests/fixtures/parser_validation_samples.csv)은 첫 파서와 PostgreSQL 표본 적재를 검증할 기준이다. 세션 전체를 확인하는 행은 `item_order`를 비워 두었다. 표본 적재 후에는 세션별 종류·건수, 저자 순서, 상태를 SQL로 확인하고 같은 스냅샷을 다시 넣었을 때 내부 ID와 건수가 유지되는지 검사한다.

## 전체 일정표·발표 상세 대조

11월 22일 공개 일정표 및 검색 결과에서 세션 **1,114개**와 발표 상세 **5,082개**를 확인했다. 프로그램북의 세션과 발표를 모두 연결했다. 같은 세션에서 번호가 다르거나 발표 제목이 반복되면 저자 목록을 대조했다. 상세 제목이 비어 있는 세 건은 세션, 번호, 저자, 초록으로 확인했다. [공개 일정표](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/EventsAAG.aspx) · [비교 집계](../reports/mirasmart_detail/summary.json) · [발표별 근거](../reports/mirasmart_detail/presentations.csv) · [세션별 근거](../reports/mirasmart_detail/sessions.csv)

프로그램북에서 비어 있던 소속 7,970행 중 7,969행을 상세 페이지에서 확인했다. 이 중 `SA01` 6행은 앞서 반영했고 이번 전체 실행에서 `informs_sample`에 7,963행을 더 채웠다. 커밋 후 저자 13,052행을 대조했으며 저자와 상위 세션·발표 ID가 유지되고 재적재 변경이 0행임을 확인했다. 남은 한 행은 `ME48` 3번의 Koki Arima로 상세 페이지에도 소속이 비어 있다. [소속과 출처 URL](../data/raw/mirasmart/informs_2026_detail_affiliations.csv) · [PostgreSQL 검증](../reports/mirasmart_detail/postgresql_verification.json) · [ME48 3번 상세](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/PresentationDetail.aspx?evdid=4853)

| 프로그램북에서 빠진 정보 | MiraSmart에서 확인한 범위 |
|---|---|
| 발표별 시작·종료 예정 시각 | 4,666건. 프로그램북의 상위 시간대보다 세밀하다. [SA01 1번 상세](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/PresentationDetail.aspx?evdid=316) |
| 보조 트랙 | 195개 세션. 예를 들어 `SA02`의 주 트랙 외에 `ENRE: Energy`가 일정표에 표시된다. [공개 일정표](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/EventsAAG.aspx) |
| 온라인 식별자와 링크 | 세션 링크의 `evt` 1,114건, 발표 상세 링크의 `evdid` 5,082건, `Print Abstract` 링크의 제출 ID 5,069건. [발표 상세 예시](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/PresentationDetail.aspx?evdid=316) |
| 미등록 표기 | 10건. 예를 들어 `SA60` 5번은 프로그램북에서 취소로 표시되며, 상세 페이지 제목에 `NOT REGISTERED`도 붙는다. [SA60 5번 상세](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/PresentationDetail.aspx?evdid=6334) |
| 초록 뒷부분 | Andrea Lodi 수요일 기조강연의 프로그램북 초록이 중간에서 끊긴다. 상세 페이지에는 GPU에서 선형계획 묶음과 분기한정 트리의 여러 노드를 병렬 처리하는 아이디어가 이어진다. [기조강연 상세](https://submissions.mirasmart.com/InformsAnnual2026/Itinerary/PresentationDetail.aspx?evdid=5813) |

별도로 온라인 `Program Number`가 프로그램북 순번과 다른 항목은 168건이고, 동일한 저자 목록의 표시 순서가 다른 항목은 736건이다. 초록 텍스트 차이 13건 중 기조강연 외 12건에서는 HTML·스타일·문자 이스케이프 차이가 확인됐다. [발표별 대조 CSV](../reports/mirasmart_detail/presentations.csv)

PostgreSQL의 `informs.presentation_with_mirasmart`에서 발표 시각, 보조 트랙, MiraSmart 식별자·링크, 미등록 표기를 조회할 수 있다. 시각 중 시작과 종료가 같은 15건과 세션 범위를 벗어난 10건도 MiraSmart의 예정 시각으로 저장했다. Andrea Lodi 기조강연의 프로그램북 초록 985자와 MiraSmart 상세판 1,759자는 각각 조회할 수 있다. [메타데이터 적재 검증](../reports/mirasmart_detail/postgresql_metadata_verification.json)
