# cli-orchestra 시스템 아키텍처 (현행 정본)

- **최종 갱신:** 2026-12-11 (Stage 4 완료 기준)
- **관련 문서:** [README (한국어)](../README.ko.md) · [설계 결정 목차 (ADR 0001~0007)](adr/README.md) · [라이브 검증 보고서](research/02-live-e2e-verification.md)

> 이 문서는 **현재 실제로 구현되어 동작하는 코드와 스킬 구조**를 기준으로 정리한 정본입니다. 초기 웹 대시보드 구상안은 [docs/archive/](archive/design-blueprint.md)에 참고용으로 보관했습니다.

---

## 1. 큰 그림: 두 개의 층으로 나뉜 구조

`cli-orchestra`는 쓰임새에 따라 가볍게도, 단단하게도 쓸 수 있도록 **2계층 구조**로 설계되어 있습니다.

1. **에이전트 스킬 층 (`skills/cli-orchestra/`):** 설치나 의존성 없이 마크다운 8개 파일만으로 동작합니다. 호스트 AI가 지휘자(Conductor) 역할을 맡아 시작 시 설치된 CLI를 자동 탐지·역할 추천(0단계)하고, `.ai_workspace/` 작업판을 관리하며 4개 역할을 나눠 수행합니다.
2. **선택형 Python 엔진 층 (`backend/` + `mcp_server/`):** 같은 5단계 흐름과 안전장치를 코드(LangGraph + FastAPI + SQLite)로 강제합니다. 서버를 껐다 켜도 멈춘 지점에서 이어서 실행할 수 있고, 구독이 없는 환경에서도 `FakeRunner`로 전체 흐름을 시연할 수 있습니다.

두 층은 프로젝트 안의 기억 파일 이름(`.ai_workspace/status.md`, `context_summary.md`, `acceptance_criteria.md`, `adr/`)과 실수 노트 형식(`memory_vault/troubleshooting/`)을 공유해 서로 이어서 쓸 수 있습니다.

---

## 2. 실제 저장소 구조

```text
cli-orchestra/
├── README.md                                 # 영문 메인 소개 (글로벌 입구)
├── README.ko.md                              # 한국어 소개
├── pyproject.toml                            # Python 3.12+, 의존성 · ruff · pytest 설정
├── .claude-plugin/                           # Claude Code 플러그인 마켓 호환 매니페스트
│   ├── marketplace.json                      # /plugin marketplace add 등록용 카탈로그
│   ├── plugin.json                           # 플러그인 메타데이터 (skills/ 자동 연결)
│   └── icon.png                              # 플러그인 디렉토리용 정사각형 PNG 아이콘
├── skills/cli-orchestra/                     # [스킬 층] 의존성 0개 에이전트 스킬 패키지 (9개 파일)
│   ├── SKILL.md                              # 지휘자 핵심 지침 (178줄, agentskills.io 호환 · 0단계 자동 탐지·초기화 포함)
│   ├── LICENSE                               # MIT
│   └── references/
│       ├── quick-run.md                      # 보통 실행에 필요한 것만 담은 한 장 카드 (시작할 때 이것만 읽음)
│       ├── cli-adapters.md                   # 0단계 탐지 · 어댑터 규약 · claude/agy 옵션 · 오류 분류 · 전환 체크리스트
│       ├── cli-adapters-other.md             # 그 밖의 CLI 5종 옵션 (배정했을 때만 읽음)
│       ├── role-benchmarks.md                # 역할별 벤치마크 기준 · 범용 4슬롯 모델 추천 알고리즘
│       ├── hub-and-memory.md                 # .ai_workspace/ 초기화 · AGENTS.md 척추 · progress.md 원장 · 상태/문서 분리 · 분량 상한
│       ├── output-schemas.md                 # 기획/검토 JSON 형식 · 사용자 관문/보고 템플릿 · ADR/실수 노트 템플릿
│       └── optional-backend.md               # 선택형 Python 백엔드 연결 안내
├── backend/app/                              # [엔진 층] 선택형 Python 오케스트레이션 백엔드
│   ├── __main__.py                           # 실행 진입점 (python -m backend.app, 토큰 생성 · 브라우저 오픈)
│   ├── main.py                               # FastAPI 앱 · 17개 API · SSE 실시간 중계 · 로컬 보안
│   ├── runners/
│   │   ├── base.py                           # CliRunner 공통 인터페이스 · 이벤트 계약 · 오류 분류 · 프로세스 정리
│   │   ├── claude_runner.py                  # Claude Code 어댑터 (stdin 전달 · stream-json · 세션 다이어트)
│   │   ├── agy_runner.py                     # Antigravity CLI(agy) 어댑터 (stream-json · denied_actions 파싱)
│   │   └── fake_runner.py                    # 구독 없는 테스트·시연용 결정적 가짜 CLI
│   ├── graph/
│   │   ├── state.py                          # LangGraph 상태 스키마(OrchestraState) · 4단계 자율 모드 타입
│   │   ├── nodes.py                          # 12개 노드 (실행 노드 6개 + 관문 노드 6개)
│   │   └── workflow.py                       # StateGraph 조립 + 프로젝트 단위 동시 실행 잠금(ProjectLockRegistry)
│   └── services/
│       ├── context_compactor.py              # 4항목 압축 전달서(1,500자 상한) · 압축률 계산
│       ├── git_snapshot.py                   # 구현 전 Git 스냅샷 · diff 조회 · 선택적 복원(복원 전 백업 포함)
│       ├── health.py                         # claude · agy 설치·버전·로그인 사전 진단 캐시
│       ├── presets.py                        # 역할/모델 프리셋 관리 (memory_vault/presets.json, 기본 3종)
│       └── run_store.py                      # 실행 이력 · SSE 이벤트 저장소 (.data/runs.sqlite, WAL)
├── mcp_server/                               # [선택 도구] 독립 실행형 stdio MCP 기억 서버
│   ├── server.py                             # FastMCP 6개 도구 (stdout 오염 차단)
│   └── store.py                              # 마크다운 원본 + SQLite FTS5 검색 + 허용 경로 경계 검증
├── backend/tests/                            # 자동화 테스트 (비라이브 80개 + 라이브 1개)
├── docs/
│   ├── guides/non-developer-guide.md         # 비개발자용 쉬운 가이드
│   ├── architecture.md                       # 현행 시스템 아키텍처 (이 문서)
│   ├── portfolio-case-study.md               # 설계 고민과 성과 사례집
│   ├── adr/                                  # 설계 결정 기록 목차 + ADR 0001~0007
│   ├── research/                             # 기술 실측(01) · 라이브 완주(02) · 스킬 드라이런(03) · 4모드 벤치마크(04)
│   └── archive/                              # 초기 구상 초안 (design-blueprint, architecture-v1)
└── dist/cli-orchestra-skill.zip              # 로컬 빌드 배포 압축본 (약 27.2KB, .gitignore 제외)
```

---

## 3. 12노드 파이프라인과 실행·관문 분리

LangGraph는 일시정지(`interrupt()`) 후 재개할 때 **멈췄던 노드를 처음부터 다시 실행**합니다. 그래서 AI를 부르는 실행 노드 안에 `interrupt()`를 넣으면 승인 버튼 한 번에 CLI가 두 번 호출되는 문제가 생깁니다.

이를 막기 위해 **실행 노드(비용 발생)**와 **관문 노드(`*_gate`, 비용 0)**를 완전히 분리했습니다([ADR-0006](adr/0006-reliability-session-diet-and-demo-mode.md)).

```mermaid
flowchart TD
    S["START"] --> R_check{"skip_research?"}
    R_check -- "아니오" --> N1["research (읽기 전용)"]
    R_check -- "예 (후속 작업)" --> N2["plan (읽기 전용)"]

    N1 --> G1["research_gate<br/>(request_review 시 멈춤)"]
    N1 -. "한도·인증·시간초과" .-> FB["fallback_gate<br/>(대체 CLI 전환 확인)"]
    G1 --> N2

    N2 --> G2["plan_gate<br/>(기본 승인 · 빈 기준 시 자동도 멈춤)"]
    N2 -. "한도·인증·시간초과" .-> FB
    G2 -- "수정 요청" --> N2
    G2 -- "승인 + Git 스냅샷 저장" --> N3["build (범위 제한 쓰기)"]

    N3 --> G3["build_gate<br/>(request_review 시 멈춤)"]
    N3 -. "권한 거부 발생" .-> PG["permission_gate<br/>(승인 시 --allowedTools 전달)"]
    N3 -. "한도·인증·시간초과" .-> FB
    PG -- "허용" --> N3
    G3 --> N4["review (읽기 전용 · 다른 모델)"]

    N4 -- "미달 & 반복 여유" --> N3
    N4 -- "미달 & 반복 한도 도달" --> RLG["review_limit_gate<br/>(되돌리기/재시도/수용/취소)"]
    N4 -. "한도·인증·시간초과" .-> FB
    N4 -- "합격" --> FG["final_gate<br/>(request_review 시 멈춤)"]

    FG --> FIN["finalize<br/>(기억·요약·지표 저장)"]
    RLG -- "수용/취소" --> FIN
    RLG -- "재시도" --> N3
    FB -- "전환 (모델·세션 초기화)" --> N1
    FIN --> E["END"]
```

- **동시 실행 방지:** `ProjectLockRegistry`가 프로젝트 폴더 경로마다 `asyncio.Lock`을 하나씩 잡아, 같은 저장소를 두 작업이 동시에 수정하지 못하게 막습니다.
- **실시간 로그 분리:** 스트리밍 조각은 그래프 상태(체크포인트 DB)에 쌓지 않고 LangGraph 측면 채널(`get_stream_writer()`)로만 흘려 체크포인트 비대화를 막습니다.

---

## 4. 4단계 자율 모드와 안전장치

| 모드 | 미리 멈추는 관문 | 구현(`build`) 권한 | 언제 쓰면 좋은가 |
| :--- | :--- | :--- | :--- |
| `request_review` | 4곳 (`research` · `plan` · `build` · `final`) | 기본(`default`) | 처음 실행하거나 중요한 변경을 단계마다 볼 때 |
| `default` *(기본)* | 1곳 (`plan_gate`) | 기본(`default`) | 일반적인 기능 개발·버그 수정 |
| `auto` | 0곳 *(합격 기준이 비어 있으면 예외적으로 멈춤)* | 기본(`default`) | 익숙한 반복 작업 |
| `turbo` | 0곳 *(합격 기준이 비어 있으면 예외적으로 멈춤)* | `claude` 자동 허용 + Git 쓰기 차단 | 격리된 빠른 실험 (`claude` 외 CLI는 자동 강등 + 경고) |

**핵심 안전장치 ([ADR-0005](adr/0005-autonomy-modes-and-safety-guards.md)):**
- **Git 쓰기 차단:** 모든 프롬프트에 커밋·푸시 금지를 명시하고, 백엔드는 `turbo`에서, 스킬은 모든 `claude` 구현 호출에서 `Bash/PowerShell(git commit/push/merge/-C:*)`를 `--disallowedTools`로 차단하며, 구현 직후 `HEAD` 해시 변경 여부를 사후 검사합니다.
- **구현 전 Git 스냅샷 & 선택적 되돌리기:** `plan_gate` 통과 직후(자동 통과 포함) 현재 `HEAD`, 변경분 스태시, 미추적 파일 목록을 체크포인트에 먼저 저장합니다. 중단 시 기본은 유지(`rollback=false`)하며, 복원 직전에는 현재 상태를 백업 스태시로 한 번 더 남기고 새로 생긴 파일은 자동 삭제하지 않습니다.

---

## 5. CLI 어댑터 계층과 토큰 절감

모든 로컬 CLI는 `CliRunner` 추상 인터페이스 하나로 감싸져 있어, 파이프라인 노드가 특정 CLI 명령줄에 묶이지 않습니다.

| 어댑터 | 전달 방식과 핵심 특징 | 실측 반영 사항 ([ADR-0007](adr/0007-live-e2e-hardening.md)) |
| :--- | :--- | :--- |
| **`ClaudeCliRunner`** | 프롬프트를 **표준 입력(stdin)**으로 전달(Windows `cmd.exe` 특수문자·8,191자 제한·`--mcp-config` 인자 흡수 회피), `stream-json --verbose` 파싱 | MCP 미지정 시 `--safe-mode`, 읽기 전용 단계 `--tools Read,Glob,Grep`, 권한 승인 재시도 시 `--allowedTools` 전달, 같은 단계 재시도 `--resume` 캐시 재사용 |
| **`AgyCliRunner`** | 네이티브 `agy.exe` 우선 탐색, `--mode plan`, `--print-timeout`(바깥 타임아웃의 90%), `stream-json` 파싱 | 읽기 전용 모드에서 셸 실행 시도 시 `denied_actions`를 권한 거부로 파싱, 검토 단계 `--json-schema` 강제 + 셸 실행 금지 지시 |
| **`FakeRunner`** | 녹화된 이벤트 흐름을 동일한 계약(`started` → `text_delta` / `tool_use` → `result` / `error`)으로 재생 | 구독 없는 시연, 오류·한도 전환 재현, 자동화 테스트(CI)에 사용 |

- **Windows 프로세스 정리:** 취소나 시간 초과 시 `taskkill /T /F /PID`로 하위 프로세스 트리(`claude.cmd → node → 도구`)까지 깔끔히 종료합니다.
- **오류 분류와 한도 전환:** HTTP 상태(429/401/403)와 정밀 문구 매칭으로 `rate_limit` · `auth` · `timeout`만 대체 전환 후보로 삼습니다. 전환 시 이전 CLI의 `role_models`와 `stage_sessions`를 반드시 초기화해 교차 오류를 막습니다(최대 2회 전환).

---

## 6. FastAPI 로컬 서버 · 실시간 중계(SSE) · 보안

실행 명령: `python -m backend.app [--port 8765] [--no-browser]`

### 제공 API (17개)
| 그룹 | 경로 | 역할 |
| :--- | :--- | :--- |
| **작업 제어** | `POST /runs`, `GET /runs`, `GET /runs/{id}`, `POST /runs/{id}/resume`, `POST /runs/{id}/cancel` | 작업 시작 · 이력/상세 조회 · 관문 승인/재개 · 태스크 단위 중단 |
| **실시간 중계** | `GET /runs/{id}/events` | Starlette `StreamingResponse` 기반 SSE (`Last-Event-ID` 0% 유실 재전송 · 15초 `: ping` · 종료 시 `204`) |
| **복원 · 이어가기** | `GET /runs/{id}/diff`, `POST /runs/{id}/rollback`, `POST /runs/{id}/followup` | 스냅샷 기준 변경 내역 비교 · 완료 후 되돌리기(`HEAD` 일치 검증) · 이전 맥락을 이어 새 작업 시작(`skip_research=True`) |
| **기억 · 지표 · 진단** | `GET /memory`, `GET /metrics/summary`, `GET /health`, `POST /health/refresh`, `GET /projects` | 프로젝트 기억 조회 · `fake` 제외 누적 성과 집계 · CLI 설치/로그인 진단 · 허용 루트 프로젝트 목록 |
| **프리셋 관리** | `GET/POST /presets`, `PUT/DELETE /presets/{id}` | `memory_vault/presets.json` 관리 (최초 실행 시 `빠른 수정` · `깊은 설계` · `시연 모드` 3종 자동 생성) |

### 로컬 보안과 저장소 3분리
- **로컬호스트 잠금:** `127.0.0.1`에만 바인딩하고 `TrustedHostMiddleware`로 외부 DNS 우회를 막습니다. 접속 토큰(환경변수/`.env` 고정 16자 이상 또는 실행마다 무작위 발급) 없이는 모든 요청을 거부하며, `uvicorn access_log=False`로 토큰이 로그에 남지 않게 합니다.
- **Windows 이벤트 루프 보호:** 서브프로세스 실행에 필수인 `ProactorEventLoop`를 서버 기동 시 검증합니다.
- **SQLite 파일 3분리:** 쓰기 잠금 경합을 피하기 위해 기억(`memory_vault/memory.sqlite`), 중단 복구 체크포인트(`.data/checkpoints.sqlite`), 실행·SSE 이벤트 로그(`.data/runs.sqlite`, WAL 모드)를 분리했습니다. 서버가 갑자기 꺼져도 재시작 시 `running` 작업을 `interrupted`로 정리해 이어서 실행할 수 있게 합니다.

---

## 7. 공유 작업판 · 기억 관리 · 컨텍스트 상한

여러 AI가 동시에 같은 파일을 쓰다 충돌하는 것을 막기 위해 **지휘자 1명만 기록(단일 기록자)** 원칙을 씁니다.

- **프로젝트 작업판 (`<project>/.ai_workspace/`):** `board.md`(스킬 전용 작업·파일 소유권 표), `status.md`, `context_summary.md`, `acceptance_criteria.md`, `adr/NNNN-*.md`
- **공통 실수 노트 (`memory_vault/troubleshooting/`):** 프로젝트가 달라도 재사용하는 `YYYYMMDD-*.md` 기록. `mcp_server/`는 마크다운을 원본으로 두고 시작 시 SQLite FTS5 검색 인덱스를 재색인합니다(`CLI_ORCHESTRA_ALLOWED_ROOT` 경로 탈출 차단 포함).
- **컨텍스트 비대화 방지 상한 6종 (`context_compactor.py` · `nodes.py`):**

| 항목 | 프롬프트 주입 상한 |
| :--- | :--- |
| 단계 간 전달서(직전 단계 결과) | **1,500자** (4항목: 목표 · 결정/합격기준 · 직전 결과 · 다음 지시) |
| 기존 `status.md` 읽기 | **300자** |
| 기존 `context_summary.md` 읽기 | **800자** |
| 기존 `acceptance_criteria.md` 읽기 | **500자** |
| 기존 ADR 목록 읽기 | **최신 8건** (제목 위주) |
| 실수 노트 사전 검색 | **상위 5건** (원인/해결 요약) |

---

## 8. 사용자 메시지 계약: 선택지 비교 카드와 정량 보고

`cli-orchestra`는 사람에게 확인할 때나 작업을 마칠 때 긴 줄글 대신 **바로 판단할 수 있는 구조화 데이터**를 전달합니다(`backend/app/graph/nodes.py`, `skills/cli-orchestra/references/output-schemas.md`).

### ① 관문별 구조화 선택 카드 (`interrupt` 페이로드)

| 관문 노드 | 사용자에게 전달되는 구조화 항목 | 고를 수 있는 행동 (`options`) |
| :--- | :--- | :--- |
| **`plan_gate`** (`plan_approval`) | 쉬운 요약(`summary`) · 왜 이 방식인가(`why`) · **대안 장단점 비교(`alternatives`: 이름/장점/단점)** · 합격 기준(`acceptance_criteria`) | 승인하고 구현 시작(`approve`) · 수정 요청(`revise`) · 취소(`cancel`) |
| **`permission_gate`** (`permission_request`) | 거부된 도구명·상세 내역(`denials`) | 허용하고 재시도(`approve`, 승인 도구 `--allowedTools` 전달) · 거절(`reject`) · 취소(`cancel`) |
| **`review_limit_gate`** (`review_limit`) | 반복 횟수(`review_loops`) · 남은 검토 이슈 목록(`issues`) | 작업 전 상태로 되돌리기(`rollback`, 1순위) · 한 번 더 수정(`retry`) · 이대로 마무리(`accept`) · 취소(`cancel`) |
| **`fallback_gate`** (`cli_fallback`) | 실패한 CLI · 단계 · 원인(`rate_limit`/`auth`/`timeout`) · 대체 후보 CLI | 대체 CLI로 이어가기(`switch`, 이전 모델·세션 자동 초기화) · 취소(`cancel`) |

*참고: 스킬 단독 실행 시에는 위 4개 관문에 더해, 작업 시작 전 설치된 CLI와 역할별 추천 배정표·자율 모드를 한 번에 확인하는 **0단계 설정 관문(`setup`)**을 먼저 거칩니다(`skills/cli-orchestra/references/role-benchmarks.md`).*

### ② 작업 마무리 정량 보고 (`finalize` · `GET /metrics/summary`)

작업이 끝나면 결과 요약과 함께 **실제 측정한 5가지 수치**를 한 번에 보고하며, `GET /metrics/summary`는 시연 모드(`fake=True`)를 제외한 실제 실행만 누적 집계합니다.
1. **단계·전체 소요 시간 (`duration_ms`, `started_at`)**
2. **토큰 사용량 (`total_tokens`, 참고값)**
3. **사람 개입 횟수 (`human_interventions`)**
4. **과거 실수 노트 적중 건수 (`troubleshooting_hits`)**
5. **전달서 문맥 압축률 (`raw_chars → compacted_chars`, `1 - compacted / raw`)**
