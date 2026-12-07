# GameOpsAgent — 게임 서버 이상 대응 AI Agent

**C++ IOCP 게임 서버의 확정 이벤트를 바탕으로 이상 징후 탐지, 역할별 AI 조사, 문서 검색, 게임 화면 분석, 관리자 조치 및 데이터 집계를 연결한 포트폴리오 프로젝트입니다.**

[Unreal 클라이언트 프로젝트](https://github.com/Gilssom/S1_IOCP_UE_Project) · [C++ 게임 서버 저장소](https://github.com/Gilssom/GameServer)

게임의 전투·피해·아이템 획득 결과는 외부 IOCP 서버가 결정합니다. Agent는 기록을 조사하고 대응 방향을 제안하며, 계정 조치는 관리자의 명시적인 확인 후 서버가 수행합니다.

## 대표 시연 시나리오

1. 두 플레이어가 Unreal PIE로 접속해 마을에서 전투 필드로 이동합니다.
2. 시험 서버에서 Dusk 몬스터의 허용 드랍 목록에 없는 아이템 `20003`을 드랍합니다.
3. 플레이어가 아이템을 획득하면 서버의 **확정 획득 이벤트**와 드랍 정의를 대조합니다.
4. 대시보드에 해당 플레이어의 이상 징후가 표시됩니다.
5. LangGraph의 **증거 분석 → 원인 분석 → 조치 제안** 역할이 조사하고, 규칙 PDF의 관련 발췌와 출처를 보고서에 남깁니다.
6. 획득 직전 자동 캡처한 게임 화면을 사건과 연결하고 VLM으로 분석합니다.
7. 관리자가 근거를 확인해 **5분 차단**을 요청하면 서버가 대상 접속을 종료하고 재로그인을 제한합니다.
8. Airflow는 별도 주기로 확정 획득 기록을 검증·집계해 Agent 전용 MySQL에 저장합니다.

이상 드랍은 **오류 주입 시연**입니다. 규칙 불일치만으로 플레이어의 악성 의도나 부정행위를 확정하지 않습니다.

## 시스템 아키텍처

![게임 서버와 AI 조사·ETL 아키텍처](docs/architecture/S1_GameOps_Architecture.png)

```mermaid
flowchart LR
    U[Unreal 클라이언트] --> S[C++ IOCP 게임 서버]
    S --> E[확정 사건 · 서버 지표]
    E --> C[수집 · 가명 처리 · 규칙 대조]
    C --> L[로컬 사건 저장소 · SQLite]
    L --> G[LangGraph 역할별 조사]
    P[규칙 PDF · 페이지 키워드 검색] --> G
    U --> V[게임 화면 캡처 · VLM]
    G --> D[Streamlit 보고서 · 운영 현황]
    V --> D
    D --> H[관리자 확인 · 조치 요청]
    H --> S
    L --> J[JSON 스냅샷 추출]
    J --> A[Airflow 검증 · 중복 제거 · 일별 집계]
    A --> M[Agent MySQL]
    M --> D
```

FastAPI는 지표·경보·조사 API를 제공합니다. 시연 화면의 사건·문서·화면 분석 기능에는 로컬 SQLite 저장소도 사용합니다. 게임 DB, Agent DB, Airflow 메타데이터 DB의 책임을 분리했습니다.

## 구현 기능

| 영역 | 구현 내용 |
|---|---|
| 수집·지표 | JSONL 지표 재생, 로컬 파일 증분 수집, 접속·패킷·큐·DB 현황 |
| 이상 탐지 | `ItemPickupCommitted`와 Dusk 드랍 정의 대조, EventId 중복 처리 방지 |
| AI 조사 | LangGraph 순차 3역할, 제한된 비식별 요약 전달, 작업 상태·결과 보존 |
| RAG | PDF 페이지 파싱, **키워드 검색**, 승인 문서 발췌 및 문서명·쪽수 표시 |
| VLM | PIE 화면 자동 캡처 연동, 화면 관측과 서버 근거 구분 |
| 관리자 대응 | 조사 결과 확인 후 시험 계정 5분 차단 요청·서버 접속 종료 |
| 대시보드 | 통합 현황, 접속자 선택, 플레이어별 사건·화면 분석, 조사 진행 팝업 |
| ETL·BI | SQLite → JSON → Airflow → Agent MySQL, 날짜별 획득·정의 외 획득 집계 |
| 실행 제한 | 명시적 OpenAI 활성화, 호출 수 제한, 실패 사건 자동 재시도 방지 |

멀티에이전트는 서로 다른 모델 제품을 병렬 운영하는 구조가 아니라 **역할을 분리한 순차 LLM 호출**입니다. RAG는 현재 벡터 DB·임베딩 검색을 사용하지 않습니다.

## 기술 구성

- **언어·환경:** Python 3.12, Windows 로컬 개발
- **웹:** FastAPI, Streamlit
- **AI:** OpenAI API, LangGraph, pypdf
- **저장소:** SQLite, MySQL 8.0.45, SQLAlchemy, PyMySQL
- **배치:** Apache Airflow 2.10.5, Docker Compose
- **검증:** pytest, Ruff
- **연동 대상:** Unreal Engine 5.8 C++ 클라이언트, 외부 Windows IOCP 게임 서버

## 폴더 구조

```text
gameops/
  collection/       # 지표 재생·수집
  storage/          # Agent DB 스키마·연결·로컬 키 로딩
  rules/            # 서버 지표 규칙
  investigations/   # 조사 실행·OpenAI 계약·예산 처리
  scenarios/        # 게임 사건 탐지·역할별 조사·화면·관리자 조치
  rag/              # PDF 등록·검색·승인 발췌
  web/              # FastAPI·대시보드 데이터·표시 로직
airflow/dags/       # 배치 검증·집계·적재
tests/              # 단위·계약·선택 통합 테스트
docs/md/            # 실행·설계·공개 범위 문서 및 SQL
docs/rag/           # S1 아이템 규칙·매뉴얼 PDF
docs/architecture/  # 시스템 아키텍처 이미지
dashboard.py        # Streamlit 진입점
```

## 로컬 실행

### 1. Python 환경 준비

프로젝트 루트에서 PowerShell로 실행합니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
Copy-Item .env.example .env
```

`.env`의 `GAMEOPS_DB_PASSWORD`, `GAMEOPS_ROOT_PASSWORD`를 각각 고유한 값으로 바꿉니다. OpenAI를 사용할 때만 `OPENAI_API_KEY`를 추가합니다. 실제 `.env`는 Git에 포함하지 않습니다.

### 2. Agent DB·API·대시보드 실행

```powershell
docker compose up -d agent-mysql
.\.venv\Scripts\python.exe -m gameops init-db
.\.venv\Scripts\python.exe -m uvicorn gameops.web.api:app --host 127.0.0.1 --port 18081 --no-proxy-headers
```

별도 터미널에서:

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard.py --server.address=127.0.0.1 --server.port=18505 --server.headless=true --browser.gatherUsageStats=false
```

대시보드: <http://127.0.0.1:18505> · API: <http://127.0.0.1:18081> · Agent MySQL: `127.0.0.1:3307`

**새로 복제한 환경에는 실제 플레이 기록이 없으므로 일부 화면이 `데이터 없음`으로 표시됩니다.** 전체 시연에는 일치하는 게임 서버·프로토콜·시험 DB와 수집기 설정이 별도로 필요합니다. Unreal 에셋, 게임 DB 백업, 과거 플레이 기록은 이 저장소에 포함하지 않습니다.

### 3. 비용 없는 테스트

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

기본 테스트는 가짜 모델·임시 저장소를 사용합니다. MySQL·실행 중인 대시보드 의존 통합 테스트는 명시적 환경변수로 선택 실행합니다. 실제 OpenAI 호출·게임 플레이 검증은 기본 테스트에 포함되지 않습니다.

### 4. 선택 기능

- [실행·연동 가이드](docs/md/실행_및_연동_가이드.md): 수집기, AI 작업자, 화면 캡처, 관리자 조치, Airflow 설정
- [검증 결과·구현 한계](docs/md/검증_및_공개범위.md): 과거 시연 인수와 공개 버전 검증 범위

## 검증 범위와 한계

- 로컬 **2인 PIE**에서 정의 외 아이템 획득 → 경보 → 역할별 조사·RAG 출처 → 자동 캡처·VLM → 관리자 차단 흐름을 사용자와 확인했습니다.
- 대상만 로비로 복귀하고 다른 플레이어는 조작을 유지하며, 차단 계정의 재로그인이 거부되는 것을 확인했습니다.
- Airflow는 원본 3건·집계 3건 일치, 검증 실패 시 기존 집계 보존, 복구 후 중복 없는 재집계를 확인했습니다.
- 위 내용은 기존 개발 환경의 시연 결과입니다. 새 PC에서의 전체 복원·운영 서버 배포·대규모 장시간 운영을 검증했다는 뜻은 아닙니다.
- 반복 접속·퀘스트 중복 보상은 합성·계약 시험 코드가 있지만, 대표 실제 플레이 통합 시연은 **정의 외 아이템 획득**입니다.
- 화면과 사건의 로컬 대조는 캡처 진위를 보장하지 않습니다. VLM 단독으로 실제 획득이나 악성 의도를 확정하지 않습니다.
- 대시보드·API는 인증을 갖춘 운영 서비스가 아닌 로컬 시연용입니다. 기본 설정은 루프백 바인딩이며 외부 공개 배포는 별도 설계가 필요합니다.

## 공개 저장소 안내

이 저장소는 기존 개발 폴더에서 **소스·테스트·재배포 가능한 S1 규칙 PDF·문서·아키텍처**를 선별한 공개용 사본입니다. API 키·DB 비밀번호·가명 키·계정 기록·로그·캡처·DB 파일·가상환경은 제외했습니다. 원래 개발 환경의 서버 연결·실행 기록·개인 경로가 담긴 내부 작업 문서도 포함하지 않습니다.

개발 과정에서 AI 코딩 도구를 활용했습니다. 외부 라이브러리는 각 프로젝트의 라이선스를 따릅니다. 전체 프로젝트에 별도의 오픈소스 라이선스를 부여하지 않았으며, 공개 열람이 모든 파일의 무제한 재사용 허가를 의미하지는 않습니다.
