# 동명이인 구분 방법 (프로그램 속 저자를 사람 단위로 묶기)

2026년 12월 4일 기준. 대상은 DB에 적재된 INFORMS 2026 프로그램(`informs.presentation_author` 13,052건)이다.
구현은 [`app/program.py`](../app/program.py)에 있고, 이 문서의 수치는 모두 아래 명령의 출력이다.

```
python app/program.py
```

DB에는 아무것도 쓰지 않는다. 읽기 전용으로 조회한 뒤 화면(관계도, 질문 화면)에서 계산한다.

## 1. 왜 필요한가

프로그램북은 저자를 **글자로만** 적는다. 발표마다 이름 한 줄과 소속 한 줄이 있을 뿐, 사람 번호가 없다.
그래서 "이 Tong Wang과 저 Tong Wang이 같은 사람인가"를 자료가 알려주지 않는다.

이름만으로 사람을 세면 서로 다른 사람이 한 사람으로 합쳐진다. 공저 관계도에서는 이것이 **가짜 다리**가 된다.
예를 들어 Yale의 Tong Wang과 Edinburgh의 Tong Wang이 한 점이 되면, 두 사람의 공저자들이 서로 2다리 사이로
보인다. "A와 B는 몇 다리"라는 답이 틀려진다.

이 문서에서 쓰는 말은 다음과 같다.

| 말 | 뜻 |
|---|---|
| 기재 | 발표 한 건에 적힌 저자 한 줄 (`presentation_author`의 한 행). 13,052건 |
| 이름 | 대소문자·악센트·문장부호를 무시하고 같은 글자인 것. 8,996개 |
| 사람 | 이 방법이 "한 사람"이라고 판단한 기재의 묶음. 9,139명 |

## 2. 입력 자료의 모양

조회는 한 문장이다 (`app/program.py`의 `MENTIONS`).

```sql
SELECT id AS mention_id, presentation_id, raw_name, coalesce(raw_affiliation, '') AS raw_affiliation
FROM informs.presentation_author
ORDER BY id
```

쓸 수 있는 단서는 이름, 소속, 그리고 같은 발표에 함께 적힌 사람들뿐이다.
`is_presenter`는 13,052건 모두 비어 있고, 이메일이나 ORCID는 프로그램북에 없다.

소속은 두 가지 꼴로 적혀 있다.

| 꼴 | 예 | 건수 |
|---|---|---|
| 짧은 꼴 (쉼표 0~1개) | `Rutgers University` / `Kelley School of Business, Indiana University` | 7,953 |
| 긴 꼴 (쉼표 2개 이상) | `MSIS, Rutgers University, Piscataway, NJ, United States` | 5,098 |
| 없음 | | 1 |

긴 꼴은 `[학과,] 기관, 도시, [주,] 국가` 순서다. 같은 사람이 발표마다 다른 꼴로 적히는 일이 흔해서,
소속 글자를 그대로 비교하면 같은 사람도 다른 소속으로 보인다. 그래서 먼저 기관 이름만 뽑아낸다(3.2절).

## 3. 방법

같은 이름의 기재들만 서로 비교한다. 이름이 다르면 같은 사람으로 묶지 않는다(한계는 6절).
한 이름 안에서, 두 기재가 같은 사람이라는 **증거**가 있으면 잇고, 이어진 것끼리 한 사람으로 묶는다.

### 3.1 이름 정리

팀원이 ORCID 대조에 쓰는 `orcid_match.normalized()`를 그대로 쓴다. 대소문자, 악센트, 문장부호를 무시한다.
`lower()`만 쓰면 9,012개인 이름이 8,996개가 된다 (`José`와 `Jose`, `Real-Rojas`와 `Real Rojas` 같은 16쌍).

### 3.2 소속에서 기관 이름 뽑기 (`institutions()`)

1. `;`나 `|`가 있으면 소속이 둘이라고 보고 따로 처리한다.
2. 긴 꼴이면 뒤에서부터 국가, 주(두 글자일 때), 도시를 떼어낸다. `Korea, Republic of`처럼 국가가 쉼표로 나뉜 경우도 처리한다.
3. `Inc`, `LLC`, `Ltd` 같은 회사 꼬리는 버린다.
4. `University of California`, `University of Texas`, `State University of New York`은 그 자체로는 어느 캠퍼스인지
   모르므로 다음 부분과 붙인다 (`University of California, Berkeley`). 이 세 개는 팀원 코드(`institution_parts`)의 목록과 같다.
5. 긴 꼴에서는 **대학 이름이 나오는 부분부터 도시 앞 부분까지**를 기관으로 본다. 대학 뒤에 캠퍼스나 단과대가 따로
   적힌 경우(`University of Tennessee, Knoxville, Knoxville, TN, United States`)와 주 이름을 풀어 쓴 경우
   (`Rice University, Houston, Texas, United States`)를 함께 처리하기 위해서다. 대학인지는 팀원의
   `institution_parts()`로 판단하고, `Institute for …`, `Institute of …`로 시작하는 부분은 대학 안의 연구소로 본다.
   대학 이름이 없으면 도시 바로 앞 부분을 쓴다 (`ISyE, Georgia Tech, Atlanta, GA, United States` → `Georgia Tech`).
6. 짧은 꼴은 쉼표로 나뉜 부분을 모두 기관 이름 후보로 둔다.

뽑은 이름은 비교하기 전에 소문자로 바꾸고 줄임말을 풀어 쓴다 (`clean()`): `Univ` → `University`,
`UC` → `University of California`, `UT` → `University of Texas`, `Penn` → `Pennsylvania`,
`Université`·`Universidad` 등 → `University`, 그리고 팀원 코드가 아는 별칭 셋(`UBC`, `POSTECH`, `UNIST`).

### 3.3 두 기재를 잇는 증거 여섯 가지

확실한 순서대로다. 뒤로 갈수록 추정이 섞인다.

| 증거 | 조건 | 예 |
|---|---|---|
| 같은 발표 | 한 발표에 같은 이름이 두 번 적혀 있다 | 소속을 짧은 꼴·긴 꼴로 두 번 적은 5건 |
| 같은 글자 | 정리한 기관 이름이 글자 그대로 같다 | `Rutgers University` = `MSIS, Rutgers University, Piscataway, …` |
| 공저자 | 두 발표에 (본인 말고) 같은 이름의 저자가 또 있다 | 소속이 달라도 같은 공저자와 발표 |
| 철자 | 띄어쓰기만 다르거나, 단어 하나가 글자 순서 바뀜·한 글자 빠짐·한 글자 더함 | `Universtiy`, `Georiga`, `Tsing Hua` = `Tsinghua` |
| 약어 | 한쪽 이름의 단어 하나가 다른 쪽 이름의 머리글자다 (3글자 이상) | `MIT`, `MIT Sloan` = `Massachusetts Institute of Technology` |
| 표현 | 기관을 가리키는 단어가 한쪽이 다른 쪽에 모두 들어 있고, 기관 종류를 나타내는 단어가 어긋나지 않는다 | `Columbia Business School` = `Columbia University`, `Georgia Tech` = `Georgia Institute of Technology` |

"표현" 규칙은 잘못 잇기 쉬워서 다음을 막아 두었다. 모두 같은 단어를 쓰지만 다른 기관이다.

| 막은 경우 | 방법 |
|---|---|
| `University of Michigan` ≠ `Michigan State University` | `state`, `college`, `tech`, `institute`, `polytechnic`, `national`, `academy`는 기관 종류를 나타내는 단어로 보고, 양쪽에 다 있으면 같아야 한다 |
| `Georgia Tech` ≠ `University of Georgia` | 위와 같음 (`institute of technology`는 `tech`로 읽는다) |
| `Washington University` ≠ `University of Washington` | `University of X`와 `X University`를 다른 종류로 본다 |
| `Boston College` ≠ `Boston University` | `college`와 `university`가 어긋난다 |
| `University of California` ≠ `University of California Berkeley` | 캠퍼스를 모르는 세 시스템 이름에는 이 규칙을 쓰지 않는다 |

"철자" 규칙도 처음에는 "글자가 90% 이상 같으면"으로 했다가 바꿨다. 그 기준으로는
`City University of Hong Kong`과 `University of Hong Kong`이 같다고 나왔고(실제 자료에서 발견),
`University of North Carolina`와 `University of South Carolina`, `Northeastern`과 `Northwestern`도 같다고 나온다.
지금 규칙은 단어 수가 같고 단어 **하나만** 다르며 그 차이가 오타 꼴일 때만 잇는다.

### 3.4 묶기

증거로 이어진 기재를 따라가며 한 묶음으로 만든다 (union-find, `groups()`).
A–B가 공저자로, B–C가 같은 소속으로 이어지면 A, B, C가 한 사람이다.

### 3.5 증거가 없어 여러 묶음으로 남은 이름

한 이름이 두 묶음 이상으로 남으면 둘 중 하나다. 정말 다른 사람이거나, 같은 사람인데 소속이 바뀌었거나
우리 규칙이 모르는 방식으로 적힌 것이다. 글자만으로는 구분할 수 없어서 **성이 얼마나 흔한가**로 나눈다.

| 그 성을 쓰는 이름이 프로그램에 | 처리 | 화면 |
|---|---|---|
| 10개 이상 | 묶음마다 다른 사람으로 **나눈다** | `Tong Wang (Yale University)`처럼 소속을 붙여 따로 보인다 |
| 10개 미만 | 한 사람으로 두되 **미확인** 표시 | 마름모(◆)와 경고 문구 |

근거는 이렇다. 성이 10개 이상의 이름에 쓰이는 경우는 92개 성, 3,367개 이름이고 Wang(250), Zhang(204), Li(201),
Chen(159), Liu(155), Lee(108), Kim(104)처럼 대부분 중국·한국계 성이다. 이런 이름은 실제로 동명이인이 많다.
(12월 3일 OpenAlex에서 확인: 저자 프로필이 Tong Wang 1,882개, Zhe Wang 2,319개, Jiawei Zhang 667개.)
반대로 성이 드문 47개 이름은 목록을 읽어 보면 대부분 같은 사람이다. 규칙이 모르는 표기 차이이거나
(`Virginia Polytechnic Institute` / `Virginia Tech`, `Cornell Tech` / `Cornell University`,
`Bath University` / `University of Bath`) 소속이 실제로 두 곳인 경우다.

기준값 10은 남은 이름 목록을 읽고 정한 값이다. 정답 자료로 맞춘 값이 아니다(6절).
바꾸려면 `app/program.py`의 `COMMON_SURNAME`만 고치면 된다.

잘못 합치는 것과 잘못 나누는 것 중에서는 **잘못 합치는 쪽을 더 피했다**. 잘못 합치면 관계도에 없는 길이 생기고,
잘못 나누면 있는 길이 안 보일 뿐이다. 나뉜 사람은 이름 옆에 소속이 보이므로 사용자가 알아볼 수 있다.

## 4. 결과

13,052건의 기재는 8,996개 이름이다. 6,832개 이름은 한 번만 나오므로 판단할 것이 없다.
두 번 이상 나오는 2,164개 이름에 증거를 하나씩 더해 가면, 기재가 모두 한 묶음이 되는 이름이 이렇게 늘어난다.

| 증거 (누적) | 한 묶음이 된 이름 | 이 증거에 해당하는 기재 쌍 |
|---|---:|---:|
| 같은 발표 | 3 | 5 |
| + 같은 글자 | 1,716 | 6,966 |
| + 공저자 | 1,871 | 1,706 |
| + 철자 | 1,877 | 30 |
| + 약어 | 1,898 | 167 |
| + 표현 | 1,992 | 464 |

남은 172개 이름은 증거가 없다.

| 처리 | 이름 | 사람 |
|---|---:|---:|
| 성이 흔해서 나눔 | 125 | 268 (둘로 109, 셋으로 14, 넷으로 2) |
| 한 사람으로 두고 미확인 표시 | 47 | 47 |

공저 관계도는 이렇게 달라진다.

| | 사람 | 공저 연결 | 가장 큰 연결 묶음 |
|---|---:|---:|---:|
| 이름만으로 | 8,996 | 14,711 | 3,190 (35.5%) |
| 이 방법으로 | 9,139 | 14,711 | 2,907 (31.8%) |

사람은 143명 늘고, 가장 큰 묶음은 283명 줄었다. 줄어든 만큼이 이름이 같다는 이유만으로 이어져 있던 부분이다.
연결 수가 그대로인 것은 나뉜 사람들 사이에 공유하는 공저자가 없기 때문이다 (있었다면 공저자 증거로 이어졌다).

## 5. 무엇을 확인했나

- **부정확한 일치 전수 확인.** 철자·약어·표현 규칙이 이은 기관 이름 쌍 155종(철자 10, 약어 24, 표현 121)을 모두 읽었다.
  다른 기관을 이은 것은 찾지 못했다. 목록은 `python app/program.py` 출력의 뒷부분에 있다.
  다만 캠퍼스가 다른 경우를 한 기관으로 본 것이 섞여 있다 (`Chinese University of Hong Kong`과 그 Shenzhen 캠퍼스 7개 이름,
  `University of Houston`과 `Clear Lake` 등). 같은 이름이라는 조건에서는 같은 사람일 가능성이 높다고 보았다.
- **규칙이 스스로 어긋나지 않는지.** 사람 이름표는 겹치지 않는다. 모든 기재에 사람이 있다. 한 사람은 이름이 하나다.
  증거가 있는 쌍이 서로 다른 사람으로 갈린 경우는 0건이다.
- **화면의 계산.** 관계도 화면의 다리 수 표는 별도로 짠 너비 우선 탐색 결과와 같다. 연결 14,711, 가장 큰 묶음 2,907,
  공저자 없는 사람 870도 별도 계산과 같다.
- **ORCID 검증 자료와 대조.** 팀원의 ORCID 시범 자료에서 `verified`인 기재 57건(ORCID 56개)과 맞춰 보았다.
  한 ORCID가 두 사람으로 갈린 경우 0, 한 사람에 ORCID가 둘인 경우 0이다.
  **그러나 기재가 둘 이상인 ORCID가 1개뿐이라 이 대조는 거의 아무것도 검증하지 못한다.** 모순이 없다는 것만 말해 준다.

## 6. 확인하지 못한 것과 알려진 한계

**정답 자료가 없다.** 그래서 "몇 %가 맞다"는 수치를 낼 수 없다. 위 확인은 눈에 띄는 오류가 없다는 뜻이지 정확도가 아니다.

1. **같은 이름, 같은 기관의 다른 사람은 구분하지 못한다.** 예를 들어 Tsinghua에 Wei Zhang이 두 명 있으면 한 사람이 된다.
   프로그램북 글자만으로는 알 방법이 없다.
2. **규칙이 모르는 별칭은 다른 기관으로 본다.** 성이 흔하면 같은 사람이 둘로 나뉜다. 지금 나뉜 125개 이름 중 목록을 읽어
   같은 사람으로 보이는 것이 10개쯤 있다: `Kaibo Liu` (UW-Madison / University of Wisconsin Madison),
   `Hengrui Zhang` (Virginia Tech / Virginia Polytechnic Institute and State University),
   `Keyi Wang` (Rutgers University / Rutgers, the State University of New Jersey),
   `Yilun Chen` (CUHK-Shenzhen 두 가지 표기), `Zhe Liu` (Imperial 두 가지 표기), `Yili Tang` (Western University / University of Western Ontario) 등.
   별칭 표를 계속 늘리는 방식은 끝이 없어서 넣지 않았다. 기관 번호(ROR)가 있으면 해결된다(7절).
3. **이직·겸직.** 소속이 정말 두 곳인 사람은 증거가 없으면 미확인 또는 분리로 남는다
   (`Ruoxuan Xiong`: Stanford / Emory는 미확인으로 남았다. `Will Ma`: Columbia / Percepta.ai는 성이 흔해 둘로 나뉘었다).
4. **공저자 증거도 이름으로 본다.** "같은 공저자"가 사실은 흔한 이름의 다른 두 사람이면 잘못 잇는다.
   두 이름이 동시에 겹쳐야 하므로 드물지만 0은 아니다.
5. **이름이 다르게 적힌 같은 사람은 합치지 않는다.** 12월 3일에 잰 바로는 가운데 이니셜 유무 11쌍
   (`Michael I. Jordan` / `Michael Jordan`), 이름 띄어쓰기 10쌍(`Jae Hong` / `Jaehong`), 성·이름 순서 13쌍이 있다.
   앞글자만 같은 이름 쌍은 662쌍인데 소속이나 공저자가 받쳐 주는 것은 24쌍뿐이어서, 자동으로 합치면 안 된다.
6. **성 기준 10은 임의다.** 서양식 이름은 성이 덜 겹쳐서 `Michael Johnson`(HelloFresh / UMass Boston),
   `Christopher Jones`(BNSF Railway / Colorado School of Mines)가 한 사람(미확인)으로 남아 있다. 아마 다른 사람이다.
7. **이름이 같은 두 대학.** Northeastern University는 보스턴과 중국 선양에 따로 있다. 지금 규칙은 둘을 구분하지 않는다.
   현재 자료에서 두 곳에 모두 나오는 이름은 없음을 확인했다.
8. **소속 형식이 깨진 경우.** `ASU, Tempe, AZ, AZ, United States`처럼 주가 두 번 적힌 1건은 기관이 `Tempe`로 뽑힌다.

## 7. 다음에 할 수 있는 일 (팀 결정 필요)

- **정답 표본 만들기.** 남은 172개 이름과 무작위 이름 100개쯤을 사람이 직접 확인해(학교 홈페이지, Google Scholar를
  손으로 열어 보는 방식) "같은 사람/다른 사람"을 적으면 정밀도와 재현율을 낼 수 있다. 발표에서 가장 설득력 있는 수치가 된다.
- **기관 번호 붙이기.** OpenAlex나 ROR의 기관 목록에는 별칭과 약어가 들어 있다. 기관 이름을 번호로 바꾸면 6절 2번이 대부분 풀린다.
- **과거 논문으로 확인.** 발표 제목으로 논문을 찾고, 그 논문의 저자 자리에서 ORCID나 OpenAlex 저자 번호를 얻으면
  이직한 사람(6절 3번)과 같은 기관의 동명이인(6절 1번)까지 구분할 수 있다. 팀원의 ORCID 대조가 이미 이 방식이다.
- **DB에 넣기.** 지금은 화면에서 계산한다(약 0.7초, 자료가 바뀌지 않으면 화면이 결과를 기억한다). 팀이 원하면 `person` 테이블과
  `presentation_author.person_id`, 그리고 증거 표(어느 기재 쌍이 무슨 증거로 이어졌는지)로 적재할 수 있다.
  증거 표는 `evidence()`가 이미 만들어 낸다. 스키마 변경이라 팀 결정 사항으로 남겨 두었다.

## 8. 코드 위치

| 무엇 | 어디 |
|---|---|
| 규칙 전체와 보고 명령 | [`app/program.py`](../app/program.py) — `institutions`, `same_institution`, `evidence`, `resolve`, `report` |
| 이름 정리, 대학 판단 | [`src/informs_program/orcid_match.py`](../src/informs_program/orcid_match.py) — `normalized`, `institution_parts` (팀원 코드, 수정하지 않음) |
| 쓰는 화면 | [`app/pages/network.py`](../app/pages/network.py) (관계도), [`app/pages/assistant.py`](../app/pages/assistant.py) (질문) |
| 조정할 수 있는 값 | `COMMON_SURNAME` (성 기준), `SYSTEMS`, `SHORT`, `KINDS`, `FILLER` |
