# ADR-0006: 실행·관문 분리, 세션 다이어트, 단일 기록자, 시연 모드 및 로컬 보안

- **상태:** 확정 (Accepted)
- **작성일:** 2026-12-11
- **관련 문서:** [현행 아키텍처](../architecture.md) · [ADR-0001](0001-core-architecture.md) · [ADR-0003](0003-agy-mcp-registration.md)

## 배경 (왜 이 결정이 필요했는가)
Stage 1 교차 코드 리뷰와 Stage 2~3 구현 과정에서 초기 청사진만으로는 해결되지 않는 실전 운영 문제가 5가지 드러났습니다.
1. LangGraph는 `interrupt()`로 멈춘 노드를 재개할 때 처음부터 다시 실행해, CLI 호출과 승인이 같은 노드에 있으면 승인 한 번에 사용량이 2배로 듭니다.
2. Claude Code를 비대화형으로 부를 때 실제 추론보다 전역 플러그인·훅·안 쓰는 도구 설명서 같은 "세션 껍데기"가 사용량의 큰 비중을 차지했습니다.
3. 여러 CLI가 동시에 기억 파일을 고치면 충돌과 맥락 오염이 생깁니다.
4. 월정액 구독이 없는 리뷰어나 CI 환경에서는 실제 CLI를 부를 수 없어 전체 흐름을 검증·시연하기 어렵습니다.
5. 로컬 서버를 열 때 인증이나 호스트 제한이 없으면 외부 웹페이지가 로컬 명령을 몰래 실행할 위험이 있습니다.

## 확정된 결정

### 1. 실행 노드와 승인 관문 노드 분리 + SQLite 파일 3분리
- AI를 호출하는 실행 노드(`research`, `plan`, `build`, `review`)는 결과를 상태에 기록만 하고, 사람 확인을 기다리는 `interrupt()`는 별도 관문 노드(`*_gate`)에서만 호출합니다(총 12노드). 재개 시 다시 도는 쪽은 비용이 0인 관문 노드뿐입니다.
- 실시간 스트리밍 조각은 체크포인트 DB에 넣지 않고 LangGraph 측면 채널(`get_stream_writer()`)로만 흘립니다.
- Windows SQLite 잠금 경합을 막기 위해 저장소를 3개 파일로 분리했습니다:
  - `memory_vault/memory.sqlite` (기억·실수 노트 검색)
  - `.data/checkpoints.sqlite` (LangGraph 중단·재개 체크포인트)
  - `.data/runs.sqlite` (작업 이력 및 SSE 이벤트 로그, WAL 모드)
- 같은 프로젝트 폴더에 두 작업이 동시에 쓰지 못하도록 `ProjectLockRegistry`로 프로젝트 단위 잠금을 겁니다.

### 2. Claude 세션 다이어트와 역할별 모델 분리
- **추론 강도는 유지하고 껍데기만 제거:** MCP 설정을 따로 넘기지 않는 호출에는 `--safe-mode`를 붙여 전역 플러그인·훅·스킬·외부 MCP 로드를 제거합니다. MCP를 지정할 때는 `--strict-mcp-config --disable-slash-commands`로 격리합니다.
- **읽기 전용 도구 축소:** `research` · `plan` · `review` 단계는 `--tools Read,Glob,Grep`만 넘겨 불필요한 내장 도구 스키마를 뺍니다.
- **역할별 모델 분리와 프리셋:** 깊은 설계가 필요한 기획(`plan`)은 고성능(`opus`), 반복 코드 작성(`build`)은 효율형(`sonnet`)으로 나눌 수 있게 `role_models`와 `presets.json`(기본 3종: `빠른 수정` · `깊은 설계` · `시연 모드`)을 제공합니다.
- **같은 단계 세션 재사용:** 동일 CLI로 재시도할 때는 `--resume <session_id>`로 앞선 프롬프트 캐시를 재활용합니다.

### 3. 기억 저장의 단일 기록자(Single-Writer) 확정
- 파이프라인 실행 중 `.ai_workspace/`와 `memory_vault/`에 기록하는 주체는 **오케스트레이터의 Python `MemoryStore` 1곳**으로 통일했습니다(스킬 모드에서도 지휘자 1명만 기록).
- `mcp_server/`는 마크다운 원본 + SQLite FTS5 검색 + 허용 경로(`CLI_ORCHESTRA_ALLOWED_ROOT`) 경계 검증을 갖춘 독립 실행 stdio 서버로 구현·단위 테스트를 완료해 두고, 외부 CLI가 직접 조회해야 할 때 선택적으로 연결할 수 있게 분리 유지합니다.

### 4. 구독 없는 시연·테스트용 `FakeRunner` 도입
- 실제 CLI와 똑같은 이벤트 계약(`started` → `text_delta` / `tool_use` → `result` / `error`)으로 녹화 흐름을 재생하는 `FakeRunner`를 구현했습니다.
- `CLI_ORCHESTRA_FAKE=1` 또는 요청별 `fake: true`로 전환하며, 성과 통계(`GET /metrics/summary`)에서는 시연 결과를 자동 제외해 실측 지표와 섞이지 않게 합니다.

### 5. 로컬 서버 보안과 끊김 없는 실시간 중계(SSE)
- 서버는 `127.0.0.1`에만 바인딩하고 `TrustedHostMiddleware`(`127.0.0.1`, `localhost`)로 DNS 리바인딩을 차단합니다.
- 모든 요청에 접속 토큰(환경변수/`.env` 고정 16자 이상 또는 실행 시 무작위 발급)을 요구하며 `uvicorn access_log=False`로 토큰 로그 노출을 막습니다.
- 실시간 중계는 별도 웹소켓 대신 Starlette `StreamingResponse` 기반 SSE로 구현하고, `.data/runs.sqlite`에 이벤트를 저장해 `Last-Event-ID`로 새로고침 시 0% 유실 재전송을 지원합니다.
- Windows에서 서브프로세스가 깨지는 것을 막기 위해 `ProactorEventLoop`를 기동 시 검사합니다.

## 검토 후 버린 대안
- *모든 CLI가 MCP로 직접 `.ai_workspace/`에 쓰기:* 동시 쓰기 충돌과 형식 훼손 위험이 커서 단일 기록자 방식으로 단순화했습니다.
- *WebSocket 양방향 서버 + 별도 `sse-starlette` 의존성:* 단방향 로그 스트리밍에는 REST `POST` + 표준 `EventSource` SSE 조합이 훨씬 단순하고 자동 재연결도 기본 제공됩니다.

## 결과
- 재개 시 중복 CLI 호출 0건, 자동화 테스트 80개 통과, 구독 없는 환경에서도 전체 승인·한도 전환·되돌리기 흐름 시연 가능.
- 후속 작업 세션 기준 신규 미캐시 입력 토큰을 8~14토큰 수준으로 유지하며 응답 시간을 20~28초대로 안정화했습니다.

## 구현 근거 및 검증
- **구현 커밋:** `ba15434` (러너·MCP 서버), `e76008f` (노드 분리·`FakeRunner`·CI), `4d3c896` (FastAPI·SSE·로컬 보안·DB 3분리·프리셋), `cfae1c0` (`--safe-mode`·읽기 전용 `--tools` 세션 다이어트), `548b9b5` (상한 메모리 읽기·세션 재사용)
- **핵심 파일:** `backend/app/graph/nodes.py`, `backend/app/graph/workflow.py`, `backend/app/runners/claude_runner.py`, `backend/app/runners/fake_runner.py`, `backend/app/main.py`, `backend/app/services/run_store.py`, `mcp_server/store.py`
- **자동 검증:** `ruff check .` 0건, `pytest -q -m "not live"` 80개 통과 (GitHub Actions Ubuntu CI 포함)
