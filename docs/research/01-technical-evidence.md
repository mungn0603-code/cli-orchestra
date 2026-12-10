# 01. 기술 근거 조사 및 로컬 실측 검증 보고서

- **작성일:** 2026-12-10
- **목적:** 구현에 들어가기 전에 사용할 도구(Claude Code CLI, Gemini CLI, LangGraph, MCP Python SDK)의 공식 사양과 실제 PC 동작을 검증해 근거 없는 가정을 제거합니다.

---

## 1. Claude Code CLI (`2.1.337`) 실측 검증

### 검증 방법
- `claude --help` 및 `claude mcp --help` 전체 옵션 확인
- 비대화형 실행 테스트: `claude -p --permission-prompts none --output-format json "Reply with exactly: OK"`

### 확인된 사실
| 항목 | 확인된 사양 / 실측 결과 | 설계 반영 사항 |
| :--- | :--- | :--- |
| **비대화형 실행** | `-p` / `--print` 사용 시 응답 출력 후 종료 | 기본 실행 모드로 채택 |
| **stdin 대기 주의** | stdin을 닫지 않으면 3초간 경고 후 진행 (`Warning: no stdin data received in 3s`) | Python 서브프로세스 호출 시 `stdin=asyncio.subprocess.DEVNULL` 필수 |
| **구조화 출력 / 스트리밍** | `--output-format json` 또는 `stream-json` + `--include-partial-messages`, `--json-schema <schema>` 지원 | 대시보드 실시간 중계엔 `stream-json`, 요약/기획 카드 강제엔 `--json-schema` 활용 |
| **권한 정책 제어** | `--permission-mode` (`plan`, `default`, `acceptEdits`, `dontAsk`, `auto`), `--permission-prompts none` | 조사·기획 단계는 `plan`(읽기 전용)으로 강제. 승인 필요 작업은 자동 거부 후 JSON의 `permission_denials` 배열로 감지해 대시보드 승인 카드로 전환 |
| **MCP 연결** | `--mcp-config <json-path>`로 세션 단위 MCP 서버 즉시 주입 가능 | 전역 설정을 오염시키지 않고 프로젝트 전용 로컬 MCP 서버를 실행 시점에만 주입 |
| **실측 응답 메타데이터** | `result`, `session_id`, `duration_ms`, `usage`(입력/출력/캐시 토큰), `permission_denials`, `is_error`, `api_error_status`, `terminal_reason` 반환 확인 | 문맥 압축률·소요 시간·한도 오류·권한 거부를 정확히 파싱 가능 |

---

## 2. Gemini CLI (`0.73.0`) 실측 검증 — 개인 계정 지원 종료 확인

### 검증 방법
- 공식 패키지(`@google/gemini-cli`) 전역 설치 및 Google 개인 계정 로그인 후 비대화형 실행 테스트
  - `gemini -p "Reply with exactly: OK" -o json`
  - `gemini -p "Reply with exactly: OK" -o stream-json`

### 확인된 사실
| 항목 | 확인된 사양 / 실측 결과 | 설계 반영 사항 |
| :--- | :--- | :--- |
| **개인 계정 종료 오류** | 로그인 후 실행 시 종료 코드 `1`과 함께 `"This client is no longer supported for Gemini Code Assist for individuals. To continue using Gemini, please migrate to the Antigravity suite of products"` 오류 반환 | 개인 월정액 계정에서는 구형 `gemini` CLI 사용 불가 (Google Cloud / Enterprise 프로젝트 ID 환경에서만 동작). 1차 기본 대상에서 제외하고 `agy`로 전환 |

---

## 2-1. Antigravity CLI (`agy` `1.5.25`) 실측 검증 — 대체 대상 채택

### 검증 방법
- `agy --version`, `agy --help` 전체 옵션 확인
- 비대화형 실행 테스트: `agy -p "Reply with exactly: OK" --output-format json`

### 확인된 사실
| 항목 | 확인된 사양 / 실측 결과 | 설계 반영 사항 |
| :--- | :--- | :--- |
| **비대화형 실행** | `-p` / `--print` 사용 시 응답 출력 후 종료 (종료 코드 `0`, 응답 시간 `3.26s` 실측) | 기본 실행 모드로 채택 |
| **구조화 출력 / 스트리밍** | `--output-format` (`text`, `json`, `stream-json`), `--json-schema <schema>` 지원 | Claude 어댑터와 동일한 정규화 이벤트 모델로 파싱 |
| **권한 정책 제어** | `--mode` (`plan`, `accept-edits`, `auto`), `--sandbox`, `--print-timeout` 지원 | 조사·기획·검토 단계는 `--mode plan`(읽기 전용)으로 강제 |
| **MCP 및 쿼터 관리** | `agy mcp` (`add`, `remove`, `list`, `enable`, `disable`), `agy usage`(계정 쿼터 조회), `agy models` 내장 | 로컬 MCP 기억 서버 연동 및 사전 쿼터 점검에 활용 |
| **실측 JSON 응답 구조** | `conversation_id`, `status` (`"SUCCESS"`), `response`, `duration_seconds`, `num_turns`, `usage` (`input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, `total_tokens`) 반환 확인 | Claude JSON 응답과 1:1 매핑하여 성과 지표(토큰·소요 시간) 통합 집계 가능 |

---

## 3. LangGraph 체크포인트 및 사람 개입(HITL) 공식 사양

### 근거 출처
- LangGraph 공식 문서 (`langgraph-checkpoint-sqlite`, `AsyncSqliteSaver`, `interrupt()`, `Command(resume=...)`)

### 확인된 사양
1. **비동기 영구 저장 (`AsyncSqliteSaver`):** FastAPI 비동기 서버 환경에서는 `langgraph.checkpoint.sqlite.aio.AsyncSqliteSaver`와 `aiosqlite`를 조합해 `thread_id` 단위로 그래프 상태를 디스크에 영구 저장합니다. 서버가 재시작돼도 일시정지된 지점부터 정확히 이어갈 수 있습니다.
2. **동적 일시정지 (`interrupt(payload)`):** 그래프 노드 내부에서 JSON 직렬화 가능한 객체(쉬운 요약 카드, 장단점 선택지, 권한 승인 요청, 한도 대체 CLI 제안)를 담아 `interrupt()`를 호출하면 즉시 실행이 멈추고 상태가 저장됩니다.
3. **사용자 결정 반영 재개 (`Command(resume=...)`):** 사용자가 대시보드에서 선택·승인하면 서버가 `graph.ainvoke(Command(resume=decision), config)` 또는 `astream(...)`으로 재개하며, 전달된 값이 `interrupt()`의 반환값으로 노드에 돌아옵니다.

---

## 4. MCP Python SDK (`FastMCP`) 공식 사양

### 근거 출처
- Model Context Protocol 공식 Python SDK (`mcp[cli]`, `mcp.server.fastmcp.FastMCP`)

### 확인된 사양
1. **기본 전송 방식(`stdio`):** `FastMCP("cli-orchestra-memory")`로 서버를 정의하고 `mcp.run()`으로 실행하면 로컬 CLI 호스트(Claude Code · Gemini CLI)와 표준 입출력(`stdio`)으로 JSON-RPC 통신합니다.
2. **stdout 오염 금지 원칙:** `stdio` 전송에서는 표준 출력이 프로토콜 채널이므로 일반 `print()` 로그를 절대 쓰지 않고 모든 진단은 `stderr`나 로그 파일로만 기록합니다.
3. **도구 정의:** Python 타입 힌트와 docstring 기반 `@mcp.tool()` 데코레이터로 검색·기록 도구를 간결하게 노출합니다.
