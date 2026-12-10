# cli-orchestra 1차 상세 아키텍처 및 단계별 구현 계획 (v1)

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
│   │   │   ├── claude_runner.py    # Claude Code CLI 어댑터 (stdin=DEVNULL, stream-json)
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
│   └── adr/0001-core-architecture.md
└── pyproject.toml                  # Python 3.12+, ruff, pytest, langgraph, fastapi, mcp
```

---

## 2. LangGraph 상태 모델 및 실행 흐름

### 상태 스키마 (`OrchestraState`)
- **작업 식별:** `thread_id`, `project_dir`, `user_request`
- **실행 정책:** `approval_mode` (`"gate" | "step" | "auto"`), `max_review_loops` (기본 `3`), `role_assignments` (역할별 `claude` / `agy` 배정)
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

### 사용량 한도 · 오류 발생 시 공통 복구 흐름
- 어느 노드에서든 CLI 어댑터가 **사용량 한도(rate limit)**, **미로그인(code 41)**, **타임아웃**을 감지하면 예외로 작업을 죽이지 않고 즉시 `interrupt({type: "cli_fallback", failed_cli, alternative_cli, reason})`를 호출합니다.
- 사용자가 대시보드에서 **"남은 CLI로 이어가기"**를 누르면 `role_assignments`에서 해당 단계 CLI를 교체해 같은 노드부터 즉시 재실행합니다.

---

## 3. CLI 어댑터 계약 (`CliRunner`)

모든 CLI를 동일한 인터페이스로 추상화해 LangGraph 노드가 특정 CLI 구현에 묶이지 않게 합니다.

| 메서드 / 필드 | 역할 |
| :--- | :--- |
| `run(prompt, cwd, permission_mode, mcp_config_path, json_schema, on_event)` | 비동기 서브프로세스 실행(`stdin=DEVNULL`), 스트리밍 이벤트를 콜백으로 전달 |
| `cancel()` | 사용자가 대시보드에서 "즉시 멈춤" 클릭 시 하위 프로세스 안전 종료 |
| `RunResult` (반환값) | `text`, `session_id`, `duration_ms`, `usage`, `permission_denials`, `error_kind` (`none \| auth \| rate_limit \| timeout \| unknown`) |

### 역할별 1차 기본 추천 배정 (설정으로 변경 가능)
| 역할 | 1차 추천 CLI | 기본 권한 모드 | 추천 근거 |
| :--- | :---: | :---: | :--- |
| **조사 (Researcher)** | Antigravity CLI (`agy`) | `plan` (읽기 전용) | 넓은 문맥 창과 자료 종합에 강점 (Gemini 모델 계열) |
| **기획 (Planner - '왜' 추론)** | Claude Code (`claude`) | `plan` (읽기 전용) | 구조적 추론과 대안 비교·ADR 정리에 강점 |
| **구현 (Builder)** | Claude Code (`claude`) | `default` + 승인 정책 | 코드 생성·리팩터링 정밀도 강점 |
| **검토 (Reviewer)** | Antigravity CLI (`agy`) | `plan` (읽기 전용) | 구현자와 다른 모델로 교차 검증(확증 편향 감소) |

---

## 4. 로컬 MCP 기억 서버 툴 6종 (`mcp_server/server.py`)

마크다운 파일을 원본으로 유지하면서 SQLite 전문 검색(`FTS5`)으로 빠르게 조회합니다. (추가 벡터 DB·임베딩 API 비용 0원)

| MCP 도구 이름 | 기능 | 사용 시점 |
| :--- | :--- | :--- |
| `search_troubleshooting(query, limit)` | 실수 노트에서 키워드 기반 과거 문제·해결법 검색 | 1단계 조사 시작 전, 오류 발생 시 |
| `record_troubleshooting(title, symptom, root_cause, fix, prevention)` | 새 실수 노트를 마크다운으로 저장하고 검색 인덱스 갱신 | 5단계 마무리, 디버깅 해결 직후 |
| `read_project_context(project_dir)` | `.ai_workspace/status.md`, `context_summary.md`, `acceptance_criteria.md` 조회 | 모든 단계 진입 시 |
| `update_project_context(project_dir, status, summary)` | 진행 상태와 압축 맥락 문서 갱신 | 각 단계 완료 시 |
| `list_adrs(project_dir)` | 확정된 설계 결정 기록(ADR) 목록·요약 조회 | 기획 · 구현 · 검토 시 |
| `write_adr(project_dir, title, context, decision, rejected_alternatives)` | 새 ADR 마크다운 파일 생성 | 기획 승인 후 |

---

## 5. 실시간 통신 방식: 왜 WebSocket 대신 SSE인가?
- 대시보드에서 서버로 보내는 요청(작업 시작 · 승인 · 방향 수정 · 멈춤)은 일반 REST API(`POST`)로 명확하게 처리하고,
- 서버에서 대시보드로 흘려보내는 실시간 로그·단계 전환·요약 카드는 **SSE(Server-Sent Events)**를 사용합니다.
- **이유:** 브라우저 표준 `EventSource`가 자동 재연결을 지원하고, FastAPI에서 코드가 훨씬 단순하며 단방향 스트리밍에 과설계가 없습니다.

---

## 6. 단계별 구현 계획 (Stage 1 ~ 4)

각 스테이지가 끝날 때마다 `ruff check .`과 `pytest`를 통과시키고 결과를 보고합니다.

| 스테이지 | 구현 범위 | 완료 검증 기준 |
| :--- | :--- | :--- |
| **Stage 1: CLI 어댑터 + MCP 기억 서버** | `pyproject.toml`, `ClaudeCliRunner`, `AgyCliRunner`, `mcp_server` 6개 툴 + SQLite FTS5 | 가짜(Mock) CLI 테스트 + 실제 `claude`·`agy` 1회 호출 통과, `ruff` · `pytest` 통과 |
| **Stage 2: LangGraph 핵심 파이프라인** | `OrchestraState`, 5개 노드, `AsyncSqliteSaver`, 3가지 개입 모드, 한도 대체 `interrupt`, 맥락 압축기 | 중단 → 서버 재시작 → `Command(resume=...)` 복구 통합 테스트 통과 |
| **Stage 3: FastAPI 서버 + SSE 스트리밍** | REST API(시작 · 승인 · 멈춤 · 지표 조회) + SSE 실시간 이벤트 송출 + 권한 거부 팝업 연동 | API 통합 테스트 및 스트리밍 이벤트 순서 검증 통과 |
| **Stage 4: 로컬 웹 대시보드** | React/Vite 대시보드 (상단 제어 바 · 쉬운 요약/장단점 카드 · 접이식 원본 로그 · 우측 기억/ADR 패널 · 성과 지표) | 실제 샘플 과제로 1단계~5단계 종단 간 시연 완료 |
