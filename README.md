# Academic Conference Assistant · INFORMS 2026

Explore the INFORMS 2026 conference program, MiraSmart presentation details, and reviewed ORCID links in PostgreSQL. The repository includes a restorable database and the source data and code needed to rebuild it.

To share a browser link with other attendees, follow the [Streamlit Community Cloud and Neon deployment guide](docs/deployment.md).

The [researcher identity and affiliation review](docs/data-decisions/researcher-identity-enrichment.md) documents how conference credits, ROR records, ORCID iDs and Google Scholar accounts were reconciled across the two meetings.

## 클론 후 전체 DB 복원하기

PostgreSQL 18 서버와 같은 버전의 클라이언트 도구를 준비한다. [전체 DB 백업](db/informs_2026.dump)은 PostgreSQL 18.6에서 생성하고 빈 DB에 복원해 검증했다. 복원에는 Python이나 외부 API 키가 필요 없다.

### 명령줄

로컬 PostgreSQL 서버를 시작하고, 클론한 저장소의 루트에서 다음 두 명령을 실행한다. `postgres`는 DB 생성 권한이 있는 자신의 PostgreSQL 계정으로 바꿀 수 있다. `informs_2026`은 새로 만들 DB 이름이다.

```sh
createdb -h localhost -U postgres -T template0 -E UTF8 informs_2026
pg_restore -h localhost -U postgres --no-owner --no-acl --single-transaction -d informs_2026 db/informs_2026.dump
```

### pgAdmin

1. 서버의 **Databases → Create → Database**에서 빈 `informs_2026` DB를 만든다. 인코딩은 `UTF8`을 사용한다.
2. 새 DB에서 **Restore…**를 열고 형식을 **Custom or tar**, 파일을 `db/informs_2026.dump`로 선택한다.
3. **Data Options → Do not save**에서 **Owner**와 **Privileges**를 켠다. **Query Options → Single transaction**을 켠 뒤 **Restore**를 누른다. 완료 후 **Schemas → informs**를 새로 고친다. [pgAdmin 복원 옵션](https://www.pgadmin.org/docs/pgadmin4/latest/restore_dialog.html)

### 복원 결과 확인

`psql -h localhost -U postgres -d informs_2026` 또는 pgAdmin의 **Query Tool**에서 실행한다. 결과는 왼쪽부터 **1,114 / 5,082 / 13,052 / 68**이다. 마지막 값은 파일럿과 독립 평가에서 ORCID 매칭 여부를 검토한 저자 행 수다.

```sql
SELECT (SELECT count(*) FROM informs.session)             AS sessions,
       (SELECT count(*) FROM informs.presentation)        AS program_items,
       (SELECT count(*) FROM informs.presentation_author) AS author_mentions,
       (SELECT count(*) FROM informs.author_orcid_match)  AS orcid_reviews;
```

발표별 상세 시각과 링크는 `informs.presentation_with_mirasmart`, 저자별 검토 결과와 근거는 `informs.presentation_author_with_orcid`에서 조회한다.

## Windows에서 원본 데이터로 표본 DB 만들기

Windows x64, Python 3.14.2, PostgreSQL 18.6에서 검증했다. 프로젝트 루트의 PowerShell에서 실행한다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts/local_sample.py
```

첫 명령 세트는 저장된 HTML로 파서 테스트를 실행한 뒤, 실제 PostgreSQL 서버를 시작해 같은 표본을 두 번 적재한다. 각 적재는 독립된 트랜잭션이다. 로더는 HTML의 크기와 SHA-256을 수집 기록과 대조하고, 커밋 전에 DB에서 12개 기대값을 검사한다. 두 번째 적재에서는 모든 표본 행의 원본 키·내부 ID·행 버전까지 첫 번째 결과와 대조한다. 같은 원본과 파서 버전으로 다시 실행하면 기존 행으로 집계된다. 이전 버전으로 적재한 표본에는 첫 재실행 때 수정된 초록이나 세션 상태가 반영될 수 있다.

로컬 DB 이름은 `informs_sample`, 스키마는 `informs`다. DB 파일과 로컬 접속 암호는 현재 사용자의 `%LOCALAPPDATA%\INFORMS-Team03-Sample`에 남는다. 서버는 실행 중에만 루프백 주소에서 접속을 받고, 명령 종료 시 정지한다. 저장된 DB를 열어보려면 다음 명령을 사용한다.

```powershell
.\.venv\Scripts\python.exe scripts/local_sample.py --shell
```

psql에서 아래 쿼리로 학회부터 저자까지의 연결을 확인한다. 종료 명령은 `\q`다.

```sql
SELECT s.session_code, p.presentation_order, p.title,
       string_agg(a.raw_name, ' | ' ORDER BY a.author_order) AS authors
FROM informs.conference c
JOIN informs.source_snapshot snap ON snap.conference_id = c.id
JOIN informs.session s ON s.snapshot_id = snap.id
JOIN informs.presentation p ON p.session_id = s.id
LEFT JOIN informs.presentation_author a ON a.presentation_id = p.id
WHERE c.slug = 'informs-annual-2026' AND s.session_code = 'SA01'
GROUP BY s.id, p.id
ORDER BY s.id, p.presentation_order;
```

### 기존 PostgreSQL에 연결하기

프로젝트용 데이터베이스와 스키마를 생성할 수 있는 계정을 준비하고 `DATABASE_URL` 또는 libpq 접속 환경변수(`PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` 등)를 설정한다. Python 환경에 `requirements.txt`를 설치한 뒤 프로젝트 루트에서 같은 로더를 직접 실행한다.

같은 DB에 계속 연결하려면 Git에서 제외되는 `.local/database-url`에 비밀번호를 뺀 접속 URL을 한 줄로 저장한다. 직접 실행할 때 접속 대상을 환경변수로 지정하면 그 값을 우선한다. 비밀번호는 libpq의 사용자별 비밀번호 파일에 둘 수 있다. Windows 기본 경로는 `%APPDATA%\postgresql\pgpass.conf`다.

```powershell
.\.venv\Scripts\python.exe -m src.informs_program
```

## 폴더 구조

| 경로 | 내용 |
|---|---|
| [db](db/) | PostgreSQL에서 전체 프로젝트 DB를 복원하는 백업 |
| [docs/slides](docs/slides/) | [프로젝트 제안서](docs/slides/proposal_team03.pdf) · [중간발표 자료](docs/slides/midterm-review.pdf) |
| [docs/source_assessment.md](docs/source_assessment.md) | 프로그램북과 온라인 일정표의 수록 범위, 누락 항목, 보강 근거 |
| [data/raw/program](data/raw/program/) | 파서가 읽는 프로그램북 HTML, 크기와 해시를 기록한 수집 기록, 표본 대조용 [공식 프로그램북 PDF](data/raw/program/2026_Annual_San_Francisco_Program_Book.pdf) |
| [data/raw/mirasmart](data/raw/mirasmart/) | 발표 상세 페이지에서 확인한 저자 소속과 보강 초록 |
| [data/raw/orcid](data/raw/orcid/) | ORCID 파일럿 검토 자료와 [평가 표본·검색 응답·기준 판정](data/raw/orcid/evaluation/) |
| [src/informs_program](src/informs_program/) | HTML 파서, PostgreSQL 적재, SQL 검증 및 결과 저장 |
| [tests/fixtures](tests/fixtures/) | 세션 선택과 파서·SQL 검증에 함께 사용하는 12개 기대값 |
| [sql](sql/) | 스키마와 표본 검증·세션 집계·행 ID 조회 SQL. 검증 쿼리의 임시 테이블은 로더가 구성한다. |
| [scripts](scripts/) | 로컬 PostgreSQL 실행과 MiraSmart·ORCID 자료 수집 및 대조 |
| [reports](reports/) | 파싱·적재 검증 결과, MiraSmart 대조 결과, ORCID 평가 보고서 |

## 첫 적재에서 확인한 결과

| 항목 | 결과 |
|---|---:|
| 세션 | 8 |
| 프로그램 항목 | 132 (일반 발표 14, 포스터 110, 패널 역할 5, 기조강연 3) |
| 저자·패널 등 참여자 표기 | 324 |
| 파서 / PostgreSQL 기대값 통과 | 12/12 · 12/12 |
| 두 번째 적재에서 신규 / 변경 행 | 0 / 0 |

[적재 로그](reports/20261121T180912367731Z/ingestion_runs.csv) · [SQL 기대값 대조](reports/20261121T180912367731Z/fixture_checks.csv) · [세션별 집계](reports/20261121T180912367731Z/session_summary.csv) · [두 적재에서 일치한 키·ID·행 버전](reports/20261121T180912367731Z/verified_row_ids.csv)

이 표본의 키는 HTML 스냅샷 안에서만 유효하다. 다른 스냅샷의 세션·연구자를 연결하는 작업과 전체 프로그램에서의 저자 분리 정확도 검증은 후속 범위다. [소스 조사](docs/source_assessment.md)

## 전체 HTML 시험 파싱

프로젝트 루트에서 다음 명령으로 데이터베이스 연결 없이 전체 프로그램북을 점검한다.

```powershell
.\.venv\Scripts\python.exe -m src.informs_program.audit
```

원본 해시를 검증한 뒤 HTML 요소 수와 파서 결과를 대조한다. [현재 파서의 전체 결과](reports/full_parse/html-program-v2/informs_2026_program_20261121T175658225Z/)에는 세션·항목별 목록, 유형별 집계, 예외 원장이 있다. 목록에서 `source_ordinal`은 해당 스냅샷에서 1부터 센 세션 또는 항목의 등장 순서다. `parser_*`는 적재용 파서의 현재 결과이고 `reviewed_*`는 원문 표기를 다시 대조한 시험 집계다. `sessions.csv`의 `status`와 `status_marker`는 세션 제목에서 읽은 값이며, 항목의 상태는 각 항목 제목에서 읽는다. `--output`으로 별도 결과 폴더를 지정할 수 있다. [수정 전 집계](reports/full_parse/informs_2026_program_20261121T175658225Z/summary.json) · [수정 후 집계](reports/full_parse/html-program-v2/informs_2026_program_20261121T175658225Z/summary.json)

## 기존 표본 DB를 전체 프로그램으로 확장하기

```powershell
.\.venv\Scripts\python.exe scripts/local_sample.py --full
```

명령은 기존 `informs_sample`에서 스냅샷 해시와 표본 세션의 원본 순번·코드·제목을 대조한 뒤 ID를 기록한다. 서버가 이미 열려 있으면 그 포트에 연결하며 해당 서버의 종료는 기존 세션이 관리한다. 프로젝트용 접속 환경변수를 설정한 경우에는 `python -m src.informs_program --full`로 같은 적재를 실행할 수 있다.

이미 `psql`에서 `informs_sample`에 접속했다면 프로젝트 루트의 PowerShell에서 실행 파일을 준비한다.

```powershell
.\.venv\Scripts\python.exe -m scripts.prepare_psql
```

출력된 `\i '…/load.sql'` 한 줄을 기존 `psql` 프롬프트에 붙여 넣는다. 이 경로의 파일은 `psql`을 실행 중인 컴퓨터에서 읽을 수 있어야 한다. 스크립트는 현재 연결에서 원본 해시와 최초 표본의 ID 8개를 확인한 뒤 전체 적재와 재적재를 실행한다. `Full load verified. All reports saved.`가 출력되면 같은 실행 시각의 `complete.csv`에서 완료 시각과 PostgreSQL 연결 프로세스 ID를 확인할 수 있다.

전체 적재와 재적재는 각각 별도 트랜잭션으로 커밋한다. 첫 커밋 직후 해당 스냅샷 전체의 원본 키, ID, PostgreSQL 행 버전(`xmin`)을 임시 테이블에 보관한다. 두 번째 커밋 후 SQL이 이 테이블과 현재 행들을 대조한다. 배치 로그는 시도마다 한 행씩 추가하며 데이터 재적재 건수에서 제외한다.

성공한 실행의 CSV는 `reports/full_load/<UTC 실행 시각>/`에 생성된다. `sample_id_check.csv`에서 표본의 최초·첫 적재·재적재 ID를, `replay_check.csv`에서 엔터티별 저장·신규·변경·삭제·동일 행 수를 확인할 수 있다. [표본 ID 대조 SQL](sql/verify_sample_ids.sql) · [재적재 대조 SQL](sql/verify_replay.sql)

## MiraSmart 발표 상세의 저자 소속

표본 및 전체 적재는 [확인된 소속 보강 CSV](data/raw/mirasmart/informs_2026_detail_affiliations.csv)를 읽어 이 프로그램북 스냅샷의 빈 소속을 채운다. CSV에 있는 발표·저자 원본 키와 상세 페이지 URL로 출처를 확인할 수 있다. 적재에 필요한 CSV는 저장소에 포함되어 있다. [전체 대조 결과](docs/source_assessment.md#전체-일정표발표-상세-대조) · [DB 검증 기록](reports/mirasmart_detail/postgresql_verification.json)

공개 일정표와 발표 페이지를 다시 읽어 대조 자료를 생성하려면 다음 명령을 사용한다. 이미 받은 페이지는 `.local/mirasmart`에서 재사용한다.

```powershell
.\.venv\Scripts\python.exe -m scripts.collect_mirasmart
.\.venv\Scripts\python.exe -m scripts.reconcile_mirasmart --export-affiliations
```

### 발표 시각, 보조 트랙, MiraSmart 식별자

전체 프로그램이 적재된 PostgreSQL에서 다음 명령을 실행한다. 앞서 저장한 대조 CSV와 [기조강연 초록 스냅샷](data/raw/mirasmart/informs_2026_mirasmart_5813_abstract.json)을 사용한다. [PostgreSQL 검증 결과](reports/mirasmart_detail/postgresql_metadata_verification.json)

```powershell
.\.venv\Scripts\python.exe -m src.informs_program.mirasmart_load
```

`informs.presentation_with_mirasmart`에서 발표와 세션을 함께 조회한다. 발표 시각은 학회 현지 날짜와 `America/Los_Angeles`를 기준으로 해석해 `timestamptz`로 저장한다. `registration_marker`의 `NULL`은 상세 페이지에 미등록 표기가 없었다는 뜻이다. 초록 인쇄 URL은 MiraSmart 로그인을 요구할 수 있다.

```sql
SELECT session_code, title, secondary_topics,
       presentation_starts_at AT TIME ZONE 'America/Los_Angeles' AS local_start,
       presentation_ends_at AT TIME ZONE 'America/Los_Angeles' AS local_end,
       mirasmart_event_id, mirasmart_detail_id, mirasmart_submission_id,
       detail_url, abstract_url, registration_marker
FROM informs.presentation_with_mirasmart
WHERE session_code = 'SA02'
ORDER BY presentation_order;

SELECT program_abstract, mirasmart_abstract, abstract
FROM informs.presentation_with_mirasmart
WHERE mirasmart_detail_id = 5813;
```

`program_abstract`는 프로그램북에서 읽은 초록이다. Andrea Lodi 기조강연의 상세판은 `mirasmart_abstract`로 보존하며, 조회용 `abstract`는 상세판이 있으면 그 버전을 반환한다.

## ORCID 파일럿

`SA01`, `SA15`, `SA36`의 저자 표기 39행을 공개 ORCID 검색으로 검토했다. ORCID 레코드와 대학 프로필, 출판사가 등록한 DOI 저자 정보 등에서 교차 확인한 경우에 `researcher`를 연결했다. `verified`는 공개 근거 검증을 뜻한다. 조회 결과의 `orcid_oauth_authenticated`에는 연구자 본인의 OAuth 인증 여부가 표시된다. [매칭 결과와 근거](reports/orcid_pilot/match_results.csv) · [PostgreSQL 적재 집계](reports/orcid_pilot/summary.json) · [ORCID의 iD 수집·공유 지침](https://info.orcid.org/documentation/collecting-and-sharing-orcid-ids/)

전체 프로그램이 적재된 상태에서 검토 결과를 오프라인으로 재현할 수 있다. 적재 명령은 원본 스냅샷과 39개 저자 행의 키·발표 제목·이름·소속을 대조하고, 동일 입력의 재적재 결과를 확인한다. [검토 데이터와 공개 응답](data/raw/orcid/informs_2026_orcid_pilot.json) · [ORCID 스키마](sql/orcid_pilot.sql)

```powershell
.\.venv\Scripts\python.exe -m src.informs_program.orcid_pilot
```

```sql
SELECT session_code, presentation_order, raw_name, raw_affiliation,
       match_status, orcid_id, evidence ->> 'reason' AS reason
FROM informs.presentation_author_with_orcid
WHERE match_status IS NOT NULL
ORDER BY session_code, presentation_order, author_order;

SELECT r.display_name, r.orcid_id, w.title, w.publication_year, w.doi
FROM informs.researcher r
JOIN informs.orcid_work w ON w.researcher_id = r.id
WHERE r.orcid_id = '0000-0002-2254-1858'
ORDER BY w.publication_year DESC NULLS LAST, w.put_code;
```

### 자동 매칭 규칙과 독립 표본 평가

파일럿 39행으로 규칙을 정했다. 학회 일요일부터 수요일까지 서로 다른 세션에서 하루 세 발표를 선정해 저자 29행을 평가했다. 파일럿과 세션·정규화된 발표 제목·저자 이름이 겹치는 발표는 제외했다. [고정된 표본](data/raw/orcid/evaluation/sample.json)

자동 규칙은 Crossref 논문에서 전체 이름이 일치하는 저자에게 직접 기재된 ORCID iD를 확인한다. 같은 논문에서 발표 제목·공저자·소속 중 두 가지 이상이 일치하거나, 제목과 DOI가 다른 논문 두 편에서 iD와 소속이 반복되고 발표와 주제어가 겹치면 후보를 제안한다. 발표 맥락에 부합하는 iD가 여럿이면 보류한다. [매칭 규칙](src/informs_program/orcid_match.py)

아래 명령은 저장된 검색 결과와 별도로 작성한 기준 판정을 읽어 두 표본의 보고서를 재현한다. `--apply`를 붙이면 독립 표본의 검토 결과를 PostgreSQL에 적재한다. `verified` 행에 연구자를 연결하고, 모든 행에 자동 제안과 공개 검토 근거를 함께 기록한다. [독립 표본 행별 판정](reports/orcid_evaluation/holdout.csv) · [파일럿 행별 판정](reports/orcid_evaluation/pilot.csv) · [정밀도·연결률 집계](reports/orcid_evaluation/summary.json)

```powershell
.\.venv\Scripts\python.exe -m src.informs_program.orcid_evaluation
```
