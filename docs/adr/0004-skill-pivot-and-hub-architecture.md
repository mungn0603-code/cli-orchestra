# ADR-0004: 범용 멀티 AI 스킬(SKILL.md) 피벗 및 파일 기반 중앙 거점(Hub) 협업 구조

- **상태:** 확정 (Accepted)
- **작성일:** 2026-12-11
- **관련 문서:** [ADR-0001](0001-core-architecture.md), [ADR-0002](0002-gemini-cli-to-agy.md), [ADR-0003](0003-agy-mcp-registration.md)

## 배경 (왜 이 결정이 필요한가)
Stage 0~3까지 Python 백엔드(LangGraph 파이프라인, FastAPI + SSE, 독립 실행 MCP 기억 서버)를 구현했다. 그런데 이 백엔드를 그대로 배포하려면 사용자가 서버와 프론트엔드를 직접 설치·실행해야 하고, 워크플로가 `claude` + `agy` 조합에 고정되어 있으며, 두 CLI 사이를 오가는 구조라 AI가 3개 이상으로 늘어나면 연결이 감당되지 않는다. 배포 방식, 특정 CLI 의존, 협업 구조, 라이선스를 한 번에 정리한다.

## 확정된 결정
1. **로컬 웹 대시보드 보류 → `agentskills.io` 표준 A안 스킬(`SKILL.md` + `references/`) 우선 출시**
   - 무거운 서버·프론트 설치 장벽을 피하고, 보안 스캔 오탐을 부르는 실행 스크립트(PowerShell ExecutionPolicy Bypass, `taskkill /F`, `git reset --hard`)를 동봉하지 않는다. 의존성 0개의 마크다운 패키지로 즉시 배포한다.
   - 기존 Python 백엔드(LangGraph + FastAPI + MCP)는 삭제하지 않고 선택적 확장 런타임으로 연결한다. 웹 대시보드 UI는 `Later`(개인 확장)로 미룬다.
2. **특정 CLI 고정 해제 → 역할 슬롯 + 교체 가능한 어댑터 규약**
   - 워크플로를 4개 역할 자리(조사자 · 기획자 · 구현자 · 검토자)로 추상화한다.
   - `claude`·`agy`는 실측 검증한 어댑터로 제공하고, 다른 CLI(`codex` 등)나 단일 에이전트가 역할만 나눠 수행하는 모드로도 치환할 수 있게 설계한다.
3. **3개 이상 AI 확장을 위한 파일 기반 중앙 칠판(Blackboard) + 지휘자 깨우기(Dispatch)**
   - 1:1 직접 소통(그물망) 대신 프로젝트 내 `.ai_workspace/`(`board.md`, `status.md`, `context_summary.md`, `acceptance_criteria.md`, `adr/`)를 단일 공유 거점으로 둔다.
   - 호스트 지휘자 1명만 기록하고(단일 기록자 원칙), 각 단계의 AI를 비대화형으로 호출한다. Claude Code Agent Teams의 Shared Task List/파일 블랙보드와 LangGraph Supervisor 패턴을 이종 CLI 환경에 맞게 적용한 것이다.
4. **MIT 라이선스 채택**
   - 저장소와 스킬 패키지의 사용·배포 권리를 명확히 한다(`LICENSE`, `pyproject.toml`).

## 검토 후 버린 대안
- *웹 대시보드 우선 완성:* 설치 장벽이 높고 완성까지 배포가 늦어진다. 스킬이 검증된 뒤에 얹어도 늦지 않다.
- *B안 실행 스크립트 동봉:* 스크립트 안의 강제 종료·강제 초기화 명령이 보안 스캔에서 오탐을 일으키고 사용자 신뢰를 떨어뜨린다.
- *1:1 양방향 자유 대화 그물망:* AI가 N개면 연결이 N(N-1)/2개로 늘고 맥락이 흩어진다. 중앙 칠판과 단일 기록자가 추적과 재현에 유리하다.

## 결과 및 감수할 제약
- **장점:** 설치 없이 마크다운만으로 배포되고, CLI를 바꿔 끼울 수 있으며, 모든 협업 기록이 `.ai_workspace/`의 파일로 남아 추적된다.
- **현재 상태:** Stage 0~3 백엔드와 Stage 4 작업(`skills/cli-orchestra/` 7개 파일 패키지, 0단계 CLI 자동 탐지·7종 어댑터·역할별 벤치마크 추천, `claude` + `agy` 실제 5단계 라이브 검증 및 4단계 자율 모드 벤치마크)까지 완료되어 있다. 현재 파이프라인은 Python `MemoryStore`로 직접 기록하며, `mcp_server/`는 독립 실행 stdio MCP 서버로 구현·단위 테스트까지 마쳤다.
- **비용:** 스킬 방식은 지휘자(호스트 AI)가 지시문을 정확히 따르는지에 의존하므로, 코드로 강제하는 LangGraph 파이프라인보다 순서 보장이 약하다. 상태 확인과 개입을 위한 시각적 UI도 당분간 없다.
- **비용:** 어댑터 규약은 `claude`·`agy` 외의 CLI(`copilot` 로컬 `--help` 확인, `codex`·`gemini`·`opencode`·`cursor-agent` 공식 문서 기반)에 대해서는 5단계 실전 라이브 검증 전까지 제한적으로 검증된 상태로 남는다.
