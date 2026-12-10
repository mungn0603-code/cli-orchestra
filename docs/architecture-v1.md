# cli-orchestra 1차 상세 아키텍처 및 단계별 구현 계획 (v1)

> **안내:** 이 문서는 초기 웹 대시보드 중심 설계 기록입니다. 스킬(`SKILL.md`) 피벗과 중앙 칠판 협업 구조, 최신 구현 현황은 [ADR-0004](adr/0004-skill-pivot-and-hub-architecture.md)와 [README](../README.md)를 참고하세요.

- **작성일:** 2026-12-10
- **기반 문서:** [design-blueprint.md](design-blueprint.md), [ADR-0001](adr/0001-core-architecture.md), [01-technical-evidence.md](research/01-technical-evidence.md)

---

## 1. 시스템 구성과 디렉터리 구조

과설계를 피하고 1차 완성(MVP)에 꼭 필요한 4개 영역으로 단순하게 나눕니다.

```text
cli-orchestra/
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI 앱 진입점 + SSE 실시간 스트림
│   │   ├── config.py               # 프로젝트 경로, 기본 모델 추천표, 타임아웃 설정
│   │   ├── schemas/                # 요청/응답·요약 카드·장단점 선택 데이터 모델
│   │   ├── runners/
│   │   │   ├── base.py             # CliRunner 추상 인터페이스 + 정규화 이벤트 모델
│   │   │   ├── claude_runner.py    # Claude Code CLI 어댑터 (프롬프트 stdin 전달, stream-json)
│   │   │   └── agy_runner.py       # Antigravity CLI (agy) 어댑터 (stream-json, --mode plan)
│   │   ├── graph/
│   │   │   ├── state.py            # LangGraph OrchestraState 정의
│   │   │   ├── nodes.py            # 조사 / '왜' 기획 / 구현 / 검토 / 요약 노드
│   │   │   └── workflow.py         # StateGraph + AsyncSqliteSaver + 3가지 개입 모드
│   │   └── services/
│   │       ├── context_compactor.py # 단계 간 4항목 압축 전달서 생성 + 압축률 계산
│   │       └── metrics.py          # 왕복 절감 · 소요 시간 · 압축률 · 실수 노트 집계
│   └── tests/                      # pytest 단위·통합 테스트 (가짜 CLI 러너 포함)
├── mcp_server/
│   ├── server.py                   # FastMCP stdio 서버 (stdout 출력 금지)
│   └── store.py                    # 마크다운 파일 읽기/쓰기 + SQLite FTS5 검색 인덱스
├── frontend/                       # 로컬 웹 대시보드 (React + Vite + TypeScript)
│   └── src/
│       ├── components/             # 상단 제어 바 / 쉬운 요약·선택 카드 / 우측 기억 패널
│       └── hooks/                  # SSE 실시간 이벤트 구독 훅
├── docs/
│   ├── design-blueprint.md
│   ├── architecture-v1.md
│   ├── research/01-technical-evidence.md
│   └── adr/                        # 0001 핵심 구조 · 0002 agy 전환 · 0003 MCP 주입 방식
└── pyproject.toml                  # Python 3.12+, ruff, pytest, langgraph, fastapi, mcp
```

---

## 2. LangGraph 상태 모델 및 실행 흐름

### 상태 스키마 (`OrchestraState`)
- **작업 식별:** `thread_id`, `project_dir`, `user_request`
- **실행 정책:** `approval_mode` (`"request_review" | "default" | "auto" | "turbo"`), `max_review_loops` (기본 `3`, 허용 `1~10`), `role_assignments` (역할별 `claude` / `agy` 배정), `role_models` (역할별 모델 지정), `prior_context` / `skip_research` (후속 지시 이어가기)
- **단계 산출물:** `research_brief`, `plan_doc` (이유 '왜' + 대안 비교 + `acceptance_criteria` + ADR 초안), `plan_approved` (`bool`), `build_summary`, `review_result` (`passed`, `issues`)
- **압축 맥락:** `handoff_summary` (다음 단계로 넘기는 4항목 압축 전달서)
- **오류/개입:** `active_interrupt` (승인 · 방향 수정 · 권한 요청 · 한도 대체 제안), `loop_count`
- **성과 지표:** `raw_chars_total`, `compacted_chars_total`, `human_interventions`, `troubleshooting_hits`, `started_at`

### 노드 및 일시정지(`interrupt`) 지점

```mermaid
flowchart TD
    S["START"] --> N1["research_node (plan 읽기 전용: 최고 사례 조사 + 실수 노트 선조회)"]
    N1 --> C1{"approval_mode == step?"}
    C1 -->|"예"| I1["interrupt: 조사 요약 확인"]
    C1 -->|"아니오"| N2["plan_node (plan 읽기 전용: '왜' 중심 기획 · 합격 기준 · ADR 초안)"]
    I1 --> N2
    N2 --> I2["interrupt: 필수 승인 관문 (쉬운 요약 + 장단점 선택 카드)"]
    I2 -->|"수정 요청"| N2
    I2 -->|"승인"| N3["build_node (표준 권한 정책: permission_denials 시 승인 interrupt)"]
    N3 --> C2{"approval_mode == step?"}
    C2 -->|"예"| I3["interrupt: 구현 결과 확인"]
    C2 -->|"아니오"| N4["review_node (plan 읽기 전용: 승인된 합격 기준 1:1 대조)"]
    I3 --> N4
    N4 -->|"미달 & loop < max"| N3
    N4 -->|"미달 & loop >= max"| I4["interrupt: 반복 한도 도달 — 사람 판단 요청"]
    N4 -->|"합격"| N5["finalize_node (쉬운 최종 요약 + 실수 노트/기억 갱신 + 성과 저장)"]
    N5 --> E["END"]
```

### 실행 노드와 관문(gate) 노드 분리 (Stage 1 리뷰 합의)
- 위 그림의 `interrupt`는 **CLI를 실행하는 노드 안에서 호출하지 않고**, 별도 관문 노드(`*_gate`)로 분리한다.
  - **이유:** LangGraph는 `Command(resume=...)`로 재개할 때 `interrupt`를 호출한 노드를 처음부터 다시 실행한다. 실행 노드 안에서 `interrupt`를 부르면 승인 한 번에 CLI가 다시 호출되어 토큰과 시간이 두 번 든다.
  - 실행 노드는 CLI 결과를 상태에 기록만 하고, 관문 노드가 그 결과를 읽어 `interrupt` 여부를 결정한다.
- **4단계 자율 모드(Stage 3 반영):**
  - `request_review`: 조사(`research_gate`) · 기획(`plan_gate`) · 구현(`build_gate`) · 최종 확정 전(`final_gate`) 4곳 모두 사람 확인.
  - `default` (기본): 기획 승인(`plan_gate`) 1곳 + 위험 권한 · 반복 한도 · 한도 초과 대체 전환 확인.
  - `auto`: 기획 승인 자동 통과(합격 기준 · ADR 저장 유지, 사람 개입 횟수 미증가), 위험 권한 · 반복 한도 · 대체 전환만 확인.
  - `turbo`: 기획 자동 통과 + `claude` 구현 시 `PermissionMode.AUTO`와 Git 쓰기 차단 목록(`--disallowedTools`)을 적용한다. 차단은 최선 노력이며, 구현 후 `HEAD` 해시(`head_after`)로 커밋 여부를 사후 탐지한다(`git push`는 `HEAD` 비교로 탐지할 수 없음). `build` 담당이 `claude`가 아닌 경우(예: 대체 전환된 `agy`)는 기존 `build_permission_mode`로 강등하고 경고 이벤트를 남긴다.
- **build 전 git 스냅샷과 선택적 되돌리기(Stage 3 반영):** `plan_gate` 승인 시점(auto·turbo 자동 통과 포함)에 `HEAD` · `git stash create` · 미추적 파일 목록(`untracked`)을 체크포인트에 먼저 저장해, 첫 `build` 도중 중단해도 스냅샷이 남는다. 작업 중단(`POST /runs/{id}/cancel`) 시 되돌리기는 선택 옵션(`rollback=false` 기본)이며, 검토 한도 초과 시에는 되돌리기를 1순위 선택지로 제안한다. 작업 완료 후에도 최신 실행이고 `HEAD`가 일치할 때만 `POST /runs/{id}/rollback`으로 복원할 수 있다(미추적 새 파일은 자동 삭제하지 않고 목록만 반환). 커밋·푸시는 하지 않는다.

### 사용량 한도 · 오류 발생 시 공통 복구 흐름
- 어느 노드에서든 CLI 어댑터가 **사용량 한도(rate limit)**, **미로그인(code 41)**, **타임아웃**을 감지하면 예외로 작업을 죽이지 않고 즉시 `interrupt({type: "cli_fallback", failed_cli, alternative_cli, reason})`를 호출합니다.
- 사용자가 대시보드에서 **"남은 CLI로 이어가기"**를 누르면 `role_assignments`에서 해당 단계 CLI를 교체해 같은 노드부터 즉시 재실행합니다.

---

## 3. CLI 어댑터 계약 (`CliRunner`)

모든 CLI를 동일한 인터페이스로 추상화해 LangGraph 노드가 특정 CLI 구현에 묶이지 않게 합니다.

| 메서드 / 필드 | 역할 |
| :--- | :--- |
| `run(prompt, options: RunOptions, on_event)` | 비동기 서브프로세스 실행. `claude`는 프롬프트를 **stdin(PIPE)**으로 전달하고(cmd.exe 메타문자 · 8191자 제한 · `--mcp-config` 가변 인자 흡수 회피), stdout(stream-json 줄 단위) · stderr · stdin을 동시에 처리해 파이프 데드락을 막는다 |
| `cancel()` | 해당 러너의 진행 중 호출을 모두 종료하고 `error_kind=cancelled` 결과를 반환하게 한다. 호출 하나만 멈추려면 그 asyncio 태스크를 취소한다(프로세스 트리 종료 후 `CancelledError` 재전파) |
| 프로세스 종료 | Windows는 `taskkill /T /F /PID`로 하위 트리까지 종료(`claude.cmd → node → 도구 프로세스`) |
| 실행 상태 | 호출 단위 지역 변수로 관리. 같은 러너 인스턴스를 여러 노드가 동시에 써도 결과가 섞이지 않는다 |
| `RunResult` (반환값) | `text`, `session_id`, `duration_ms`, `usage`, `permission_denials`, `error_kind` (`none \| auth \| rate_limit \| timeout \| cancelled \| unknown`) |

### 실시간 이벤트 계약 (`RunnerEvent.kind`)
| kind | 의미 | 발생 |
| :--- | :--- | :--- |
| `started` | 프로세스 시작 직전 | 호출당 1회 |
| `text_delta` | 모델 텍스트 조각 | 0회 이상 |
| `tool_use` | 도구 호출(`message`=도구 이름, `raw`=원본 블록) | 0회 이상 |
| `result` | 정상 종료(종료 이벤트) | 호출당 1회, `error`와 배타 |
| `error` | 실패 종료(`raw.error_kind`에 `timeout`·`rate_limit` 등) | 호출당 1회, `result`와 배타 |

- 최종 `RunResult`는 stream의 마지막 `result` 이벤트에서 만들고, 그런 이벤트가 없으면 stdout 전체에서 마지막 JSON 객체를 찾는 기존 방식으로 대체한다.
- `claude`는 `--output-format stream-json --verbose`가 필요하다. 세션 껍데기 토큰 낭비를 막기 위해 MCP 설정이 없을 때는 `--safe-mode`(OAuth 구독 로그인과 모델 추론은 유지하면서 글로벌 플러그인·훅·스킬·외부 MCP 제거), MCP 설정이 있을 때는 `--strict-mcp-config --disable-slash-commands`를 붙인다. 읽기 전용 단계(`research`·`plan`·`review`)는 `--tools Read,Glob,Grep`으로 불필요한 내장 도구 스키마도 제거한다. `agy`의 stream-json 중간 이벤트 스키마는 실측 결과로 매핑을 고정했다.
- `agy --print-timeout`은 바깥 타임아웃의 90%로 설정해서, `agy`가 강제 종료되기 전에 스스로 구조화된 오류를 낼 수 있게 한다.

### 역할별 1차 기본 추천 배정 및 모델 분리 (프리셋으로 변경 가능)
| 역할 | 1차 추천 CLI | 기본 프리셋 모델 (`깊은 설계` / `빠른 수정`) | 기본 권한 모드 | 추천 근거 |
| :--- | :---: | :---: | :---: | :--- |
| **조사 (Researcher)** | Antigravity CLI (`agy`) | CLI 기본값 | `plan` (읽기 전용) | 넓은 문맥 창과 자료 종합에 강점 (Gemini 모델 계열) |
| **기획 (Planner - '왜' 추론)** | Claude Code (`claude`) | `opus` / `sonnet` | `plan` (읽기 전용) | 깊은 설계는 `opus`, 빠른 수정은 `sonnet`으로 한도 절약 |
| **구현 (Builder)** | Claude Code (`claude`) | `sonnet` / `sonnet` | `default` (Turbo 시 `auto`) | 반복 코드 생성·편집은 `sonnet`으로 5시간 한도 절약 |
| **검토 (Reviewer)** | Antigravity CLI (`agy`) | CLI 기본값 | `plan` (읽기 전용) | 구현자와 다른 모델로 교차 검증(확증 편향 감소) |

---

## 4. 로컬 MCP 기억 서버 툴 6종 (`mcp_server/server.py`)

마크다운 파일을 원본으로 유지하면서 SQLite 전문 검색(`FTS5`)으로 빠르게 조회합니다. (추가 벡터 DB·임베딩 API 비용 0원)

| MCP 도구 이름 | 기능 | 사용 시점 |
| :--- | :--- | :--- |
| `search_troubleshooting(query, limit)` | 실수 노트에서 키워드 기반 과거 문제·해결법 검색 | 1단계 조사 시작 전, 오류 발생 시 |
| `record_troubleshooting(title, symptom, root_cause, fix, prevention)` | 새 실수 노트를 마크다운으로 저장하고 검색 인덱스 갱신 | 5단계 마무리, 디버깅 해결 직후 |
| `read_project_context(project_dir)` | `.ai_workspace/status.md`, `context_summary.md`, `acceptance_criteria.md` 조회 | 모든 단계 진입 시 |
| `update_project_context(project_dir, status, summary, acceptance_criteria)` | 진행 상태 · 압축 맥락 · 합격 기준 문서 갱신 | 각 단계 완료 시 |
| `list_adrs(project_dir)` | 확정된 설계 결정 기록(ADR) 목록·요약 조회 | 기획 · 구현 · 검토 시 |
| `write_adr(project_dir, title, context, decision, rejected_alternatives)` | 새 ADR 마크다운 파일 생성 | 기획 승인 후 |

### 서버 경계와 안정성 (Stage 1 리뷰 반영)
- **경로 경계:** `project_dir`는 `Path(project_dir).resolve().is_relative_to(root)`를 만족하는 실존 디렉터리만 허용한다. `root`는 `CLI_ORCHESTRA_ALLOWED_ROOT`이고, 설정하지 않으면 저장소의 상위 폴더(예: `C:\dev`)를 쓴다. `..` 경로 탈출과 심볼릭 링크 탈출 모두 `resolve()` 후 검사하므로 막힌다.
- **vault 경로:** 기본값은 `<repo>/memory_vault`(절대경로)이다. CLI가 어느 cwd에서 서버를 띄워도 기억 저장소가 하나로 유지된다.
- **import 부작용 제거:** `create_server()`는 `__main__`에서만 호출한다(`python -m mcp_server.server`).
- **SQLite:** 모든 연결을 `contextlib.closing`으로 닫는다. Windows에서 DB 파일 잠금이 남지 않는다.
- **재색인:** 마크다운이 원본이다. 서버를 시작할 때 `reindex_troubleshooting()`이 실수 노트 폴더를 다시 읽어 색인을 재구성하므로, Obsidian 등에서 고치거나 지운 내용이 반영된다.
- **MCP 주입:** `claude`는 `--mcp-config … --strict-mcp-config`, `agy`는 전역 1회 등록([ADR-0003](adr/0003-agy-mcp-registration.md)).

---

## 5. 실시간 통신 방식: 왜 WebSocket 대신 SSE인가?
- 대시보드에서 서버로 보내는 요청(작업 시작 · 승인 · 방향 수정 · 멈춤)은 일반 REST API(`POST`)로 명확하게 처리하고,
- 서버에서 대시보드로 흘려보내는 실시간 로그·단계 전환·요약 카드는 **SSE(Server-Sent Events)**를 사용합니다.
- **이유:** 브라우저 표준 `EventSource`가 자동 재연결을 지원하고, FastAPI에서 코드가 훨씬 단순하며 단방향 스트리밍에 과설계가 없습니다.

### localhost 보안 · DB 3분리 · 실행 진입점 (Stage 3 반영)
- 서버는 `127.0.0.1`에만 바인드하고(`0.0.0.0` 금지), `TrustedHostMiddleware`(`127.0.0.1`, `localhost`)로 DNS 리바인딩을 막는다.
- 시작 시 무작위 토큰을 발급하거나, 환경변수/`CLI_ORCHESTRA_TOKEN`(`.env` 포함, 최소 16자)이 있으면 고정 토큰을 사용한다. 모든 REST 요청은 `Authorization: Bearer <token>`, SSE는 `EventSource` 제약상 `?token=<token>`(또는 Bearer 헤더)을 요구하며, `uvicorn` `access_log=False`로 토큰 로그 노출을 차단한다.
- 실행 진입점은 `python -m backend.app`이며, 시작 시 토큰을 fragment(`#token=`)에 붙인 주소를 브라우저로 자동 연다(`--no-browser` 지원). CORS는 `CLI_ORCHESTRA_DASHBOARD_ORIGIN`이 설정된 경우에만 단일 출처로 연다.
- SQLite 잠금 경합을 피하기 위해 파일을 3개로 분리한다: `memory_vault/memory.sqlite`(MCP 기억) · `.data/checkpoints.sqlite`(`AsyncSqliteSaver`) · `.data/runs.sqlite`(`runs`/`events` WAL 모드).
- 서버 재시작 시 `running`으로 남은 실행은 `interrupted` 상태로 정리해 `POST /runs/{id}/resume {"action": "continue"}`로 이어서 실행할 수 있게 한다.

### Windows 이벤트 루프 주의
- asyncio 서브프로세스는 Windows에서 `ProactorEventLoop`에서만 동작한다(Python 3.8+ 기본값). `SelectorEventLoop`를 강제하는 설정(일부 라이브러리의 `WindowsSelectorEventLoopPolicy`, uvicorn `--loop` 옵션 등)을 쓰면 `NotImplementedError`가 난다. FastAPI/uvicorn 기동 설정과 테스트 모두 Proactor 기본값을 유지한다.

---

## 6. 단계별 구현 계획 (Stage 1 ~ 4)

각 스테이지가 끝날 때마다 `ruff check .`과 `pytest`를 통과시키고 결과를 보고합니다.

| 스테이지 | 구현 범위 | 완료 검증 기준 |
| :--- | :--- | :--- |
| **Stage 1: CLI 어댑터 + MCP 기억 서버** | `pyproject.toml`, `ClaudeCliRunner`, `AgyCliRunner`, `mcp_server` 6개 툴 + SQLite FTS5 | 가짜(Mock) CLI 테스트 + 실제 `claude`·`agy` 1회 호출 통과, `ruff` · `pytest` 통과 |
| **Stage 2: LangGraph 핵심 파이프라인** | `OrchestraState`, 5개 노드, `AsyncSqliteSaver`, 3가지 개입 모드, 한도 대체 `interrupt`, 맥락 압축기 | 중단 → 서버 재시작 → `Command(resume=...)` 복구 통합 테스트 통과 |
| **Stage 3: FastAPI 서버 + SSE 스트리밍** | REST API(시작 · 승인 · 멈춤 · 지표 조회) + SSE 실시간 이벤트 송출 + 권한 거부 팝업 연동 | API 통합 테스트 및 스트리밍 이벤트 순서 검증 통과 |
| **Stage 4: 로컬 웹 대시보드** | React/Vite 대시보드 (상단 제어 바 · 쉬운 요약/장단점 카드 · 접이식 원본 로그 · 우측 기억/ADR 패널 · 성과 지표) | 실제 샘플 과제로 1단계~5단계 종단 간 시연 완료 |

### FakeRunner 시연 모드
- `CliRunner`를 구현한 `FakeRunner`가 미리 녹화한 stream-json 줄을 같은 이벤트 계약(`started → text_delta/tool_use → result|error`)으로 재생한다.
- 용도는 두 가지다. (1) 사용량 한도나 미로그인 상태에서도 Stage 2~4 통합 테스트와 대시보드 시연을 돌린다. (2) `rate_limit`·`timeout` 같은 오류 경로를 확정적으로 재현해 `cli_fallback` interrupt를 검증한다.
- 설정 하나(예: `CLI_ORCHESTRA_FAKE=1`)로 전환하고, 대시보드에는 "시연 모드" 배지를 표시해 실측 지표와 섞이지 않게 한다.

### 실측 지표 4개 (성과 저장 기준)
| 지표 | 계산 | 출처 |
| :--- | :--- | :--- |
| **사람 개입 횟수** | 작업당 `interrupt` 응답 수(승인 관문 제외 / 포함 각각) | `human_interventions` |
| **단계 소요 시간** | 노드별 `RunResult.duration_ms` 합과 작업 전체 경과 시간 | `RunResult`, `started_at` |
| **맥락 압축률** | `1 - compacted_chars_total / raw_chars_total` | 압축기 |
| **실수 노트 재사용** | `search_troubleshooting` 적중 수와, 적중 후 같은 오류 재발 여부 | `troubleshooting_hits` |

- 토큰 사용량(`usage`)은 참고값으로만 기록하고 성과 지표로 쓰지 않는다. 시연 모드 결과는 집계에서 뺀다.
