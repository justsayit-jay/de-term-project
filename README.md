# ORCID raw data 수집

ORCID Public API의 `/record` endpoint를 인증 없이 호출하고, 반환된 전체
JSON 구조를 `data/orcid/raw/{ORCID_ID}.json`에 저장합니다. 필드를 삭제하거나
변환하지 않으며 UTF-8, `ensure_ascii=False`, 2칸 들여쓰기를 사용합니다.
같은 ORCID를 다시 수집하면 기존 파일을 덮어씁니다.

## 설치 및 실행

저장소 루트에서 실행합니다. Python 3.10 이상이 필요합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python fetch_orcid.py 0000-0002-3141-7859
```

이미 `requests`가 설치된 Python 환경에서는 다음과 같이 실행해도 됩니다.

```powershell
python fetch_orcid.py 0000-0002-3141-7859
```

성공하면 다음 메시지를 출력합니다.

```text
Fetching ORCID record: 0000-0002-3141-7859
Saved: data/orcid/raw/0000-0002-3141-7859.json
```

입력은 하이픈이 포함된 ORCID iD이며, 마지막 체크섬 문자는 숫자 또는
대문자 `X`여야 합니다. 형식과 체크섬을 검증한 후 요청합니다.
체크섬 알고리즘은 [ORCID 공식 설명](https://support.orcid.org/hc/en-us/articles/360006897674-Structure-of-the-ORCID-Identifier)을 따릅니다.

요청에는 `Accept: application/vnd.orcid+json`만 지정하고 OAuth 토큰이나
API credential은 사용하지 않습니다. 연결 timeout은 5초, 응답 읽기
timeout은 30초입니다. 읽기 timeout은 전체 다운로드 시간 제한이 아니라
서버로부터 데이터를 기다리는 시간 제한입니다.

잘못된 iD, 존재하지 않는 record(404), HTTP 오류, 연결 오류, timeout,
JSON 파싱 오류, 파일 저장 오류는 ORCID iD가 포함된 메시지로 표준 오류에
출력하며 종료 코드는 `1`입니다. 성공 시 종료 코드는 `0`입니다.

## 함수 계약

- `validate_orcid_id(orcid_id: str) -> None`: 형식/체크섬 오류 시 `ValueError`.
- `fetch_orcid_record(orcid_id: str) -> Any`: 전체 JSON을 반환합니다.
  입력 오류는 `ValueError`, 요청/HTTP/JSON 오류는 `RuntimeError`로 전달합니다.
- `save_orcid_record(orcid_id: str, data: Any, output_dir: str | Path) -> Path`:
  디렉터리를 생성하고 JSON을 저장한 뒤 경로를 반환합니다.
  입력 오류는 `ValueError`, 파일시스템 오류는 `OSError`로 전달합니다.
- `main(argv: list[str] | None = None) -> int`: CLI 흐름과 메시지 출력을 담당합니다.

함수는 다른 Python 코드에서도 import하여 재사용할 수 있습니다.
출력 디렉터리는 현재 작업 디렉터리를 기준으로 해석됩니다.

## 테스트

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
```

테스트는 API 응답을 mock하여 오류 처리와 JSON 보존을 검증하므로
네트워크 연결 없이 실행할 수 있습니다.
