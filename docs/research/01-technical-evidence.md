# 01. 착수 전 기술 실측 보고서 (가정 대신 직접 돌려본 근거)

- **작성일:** 2026-12-10 (가독성·근거 보강: 2026-12-11)
- **관련 결정:** [ADR-0001](../adr/0001-core-architecture.md) · [ADR-0002](../adr/0002-gemini-cli-to-agy.md) · [ADR-0003](../adr/0003-agy-mcp-registration.md)
- **반영 커밋:** `555a05d`, `ba15434`

---

## 한눈에 보는 결론 (왜 먼저 확인했고, 무엇을 얻었는가)

- **왜 했는가:** 문서나 추측만 믿고 구현에 들어가면, 실제 PC의 CLI 옵션이 다르거나 계정이 막혀 코드를 통째로 다시 짜야 합니다.
- **무엇을 했는가:** 코드를 한 줄도 쓰기 전에 내 PC에서 `claude`, 구형 `gemini`, `agy` 3개 도구를 직접 호출해 비대화형 실행·읽기 전용 모드·구조화 출력·MCP 연결 가능 여부를 실측했습니다.
- **어떤 결과가 나왔는가:** 개인용 구형 `gemini` CLI가 지원 종료돼 실행 불가(종료 코드 `1`)임을 **구현 착수 전에 발견**해, 공식 후속 도구인 `agy`(`3.26초` 정상 응답, 종료 코드 `0`)로 즉시 전환했습니다. 재작업 비용 **0건**으로 Stage 1에 진입할 수 있었습니다.

| 검증 대상 | 실측 결과 | 설계에 바로 반영한 내용 | 근거 파일 |
| :--- | :---: | :--- | :--- |
| **Claude Code (`claude 2.1.337`)** | **통과** | 비대화형 실행, 실시간 JSON 스트림, 읽기 전용(`plan`), 세션별 MCP 격리 채택 | `backend/app/runners/claude_runner.py` |
| **구형 Gemini CLI (`0.73.0`)** | **탈락 (종료 코드 `1`)** | 개인 계정 지원 종료 오류 확인 → 구현 전 제외 | [ADR-0002](../adr/0002-gemini-cli-to-agy.md) |
| **Antigravity CLI (`agy 1.5.25`)** | **통과 (`3.26초`, 코드 `0`)** | `gemini` 대체 어댑터로 채택. `plan` 모드 · JSON 스키마 · 쿼터 조회 활용 | `backend/app/runners/agy_runner.py` |
| **LangGraph · FastMCP 공식 사양** | **확인 완료** | SQLite 중단·재개(`AsyncSqliteSaver`) 및 로컬 stdio 기억 서버 구조 확정 | `backend/app/graph/workflow.py`, `mcp_server/server.py` |

---

## 1. Claude Code CLI (`2.1.337`) 실측

### 왜 확인했는가
`claude`를 사람 대신 프로그램이 호출하려면 ① 대화창 없이 한 번에 답하고 종료돼야 하고 ② 읽기 전용 단계에서 파일을 못 건드리게 막아야 하며 ③ 토큰·오류·권한 거부 정보를 숫자와 JSON으로 받아야 합니다.

### 직접 실행한 검증 명령
```powershell
claude --help
claude mcp --help
claude -p --permission-prompts none --output-format json "Reply with exactly: OK"
```

### 확인된 사실과 설계 반영

| 확인 항목 | 직접 확인한 동작 | 왜 중요했고 어떻게 반영했는가 |
| :--- | :--- | :--- |
| **한 번에 실행하고 종료** | `-p` (print 모드)로 응답 출력 후 즉시 종료 | 기본 비대화형 실행 방식으로 채택 |
| **표준 입력 대기 주의** | 입력 통로(stdin)를 안 닫으면 3초 경고 발생 (`Warning: no stdin data received in 3s`) | 이후 Windows 특수문자·길이 제한까지 함께 해결하려고 프롬프트를 **stdin으로 직접 전달**하도록 설계 (`claude_runner.py`) |
| **실시간 중계와 형식 강제** | `--output-format stream-json --verbose`, `--json-schema` 지원 | 진행 상황은 줄 단위 스트림으로, 검토 결과는 지정된 JSON 형식으로 강제 |
| **권한 정책 제어** | `--permission-mode` (`plan`, `default`, `acceptEdits`, `auto`), `--permission-prompts none` | 조사·기획·검토는 읽기 전용(`plan`) 고정. 막힌 작업은 `permission_denials` 배열로 받아 사람 승인 카드로 전환 |
| **세션별 MCP 서버 주입** | `--mcp-config <파일>` + `--strict-mcp-config` 지원 | 다른 프로젝트 MCP 설정이 섞이지 않게 실행마다 격리 주입 ([ADR-0003](../adr/0003-agy-mcp-registration.md)) |
| **응답 수치 메타데이터** | `duration_ms`, `usage`(입력·출력·캐시 토큰), `session_id`, `api_error_status`, `is_error` 반환 확인 | 소요 시간 · 토큰 · 오류 원인을 추정이 아닌 **실측값**으로 집계 가능 |

---

## 2. 구형 Gemini CLI (`0.73.0`) 탈락 → Antigravity CLI (`agy 1.5.25`) 채택

### 왜 확인했는가
초기 구상에서는 `claude`와 구형 `gemini` CLI(`@google/gemini-cli`)를 묶을 계획이었습니다. 추가 API 결제 없이 개인 월정액 계정만으로 돌아가는지 먼저 확인했습니다.

### 직접 실행한 결과 (근거)
1. **구형 `gemini` CLI 실패 (`종료 코드 1`):**
   - 실행: `gemini -p "Reply with exactly: OK" -o json`
   - 실제 오류 원문:
     > `This client is no longer supported for Gemini Code Assist for individuals. To continue using Gemini, please migrate to the Antigravity suite of products`
   - **판단:** Google Cloud 기업 결제를 붙이지 않으면 쓸 수 없어 "추가 과금 0원" 원칙과 어긋납니다. 구현 전에 깔끔히 제외했습니다([ADR-0002](../adr/0002-gemini-cli-to-agy.md)).

2. **후속 도구 `agy` (`1.5.25`) 통과 (`종료 코드 0`, 응답 `3.26초`):**
   - 실행: `agy -p "Reply with exactly: OK" --output-format json`
   - 확인된 기능:

| 확인 항목 | 직접 확인한 동작 | 설계 반영 |
| :--- | :--- | :--- |
| **비대화형 실행** | `-p`로 정상 응답 (`3.26초`, 종료 코드 `0`) | 1차 조사·검토 담당 어댑터로 채택 |
| **실시간 스트림·스키마** | `--output-format stream-json`, `--json-schema` 지원 | `claude`와 똑같은 이벤트 형식으로 통합 파싱 |
| **읽기 전용 및 시간 제한** | `--mode plan`, `--print-timeout` 지원 | 조사·검토 읽기 전용 고정, 바깥 타임아웃의 90%로 내부 타임아웃 설정 |
| **MCP·쿼터 관리** | `agy mcp add/list`, `agy usage`, `agy models` 내장 | 전역 1회 MCP 등록([ADR-0003](../adr/0003-agy-mcp-registration.md)) 및 잔여 한도 확인에 활용 |
| **응답 수치 메타데이터** | `conversation_id`, `status: "SUCCESS"`, `duration_seconds`, `usage`(`input`/`output`/`thinking`/`cache_read`/`total_tokens`) 반환 | `claude` 수치와 1:1 매핑해 통합 성과 집계 |

---

## 3. 오케스트레이션 엔진(LangGraph)과 기억 서버(MCP) 공식 사양 확인

### 왜 확인했는가
"사람이 승인할 때까지 작업을 멈췄다가, PC나 서버를 껐다 켜도 그 자리에서 이어가는 기능"과 "여러 AI가 같은 실수 노트를 조회하는 기능"을 억지로 직접 구현하지 않고 검증된 표준 위에 올리기 위해 사양을 확인했습니다.

| 기술 요소 | 공식 사양에서 확인한 핵심 기능 | 우리 구조에 적용한 방식 |
| :--- | :--- | :--- |
| **LangGraph 체크포인트 (`AsyncSqliteSaver`)** | `thread_id` 단위로 그래프 상태를 SQLite 파일에 영구 저장 | `.data/checkpoints.sqlite`에 분리 저장해 서버 재시작 후에도 이어서 실행 (`backend/app/main.py`) |
| **LangGraph 사람 개입 (`interrupt` / `Command(resume)`)** | 노드 안에서 JSON 카드(요약·대안·선택지)를 던지며 즉시 멈추고, 사용자의 선택을 받아 재개 | 이후 리뷰에서 재개 시 중복 호출을 막기 위해 실행 노드와 관문 노드를 분리 ([ADR-0006](../adr/0006-reliability-session-diet-and-demo-mode.md)) |
| **MCP Python SDK (`FastMCP`, `stdio`)** | 표준 입출력으로 로컬 AI 도구와 JSON-RPC 통신 (`stdout`에 일반 출력 금지) | `mcp_server/server.py`에 6개 도구 구현, 진단은 모두 `stderr`로만 기록 |
