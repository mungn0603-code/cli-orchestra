# cli-orchestra

추가 API 결제 없이, 이미 구독 중인 **로컬 공식 AI 터미널 도구(Claude Code · Antigravity CLI `agy`)**를 묶어 여러 AI가 역할을 나눠 협업하게 하는 프로젝트입니다. 두 개의 층으로 구성됩니다.

- **(a) 멀티 AI 오케스트레이션 스킬:** `agentskills.io` 호환, 의존성 0개의 마크다운 패키지(`SKILL.md`). **Stage 4 피벗 진행 중이며 아직 저장소에 포함되어 있지 않습니다.**
- **(b) Python 로컬 오케스트레이션 백엔드:** LangGraph 12노드 파이프라인, FastAPI + SSE 서버, 독립 실행형 로컬 MCP 기억 서버. Stage 0~3 구현 완료.

## 왜 만들었는가
- 월정액 AI를 쓰면서 여러 세션을 오가며 사람이 직접 복사·붙여넣기로 대화를 중계하면 시간도 오래 걸리고, 맥락을 매번 다시 설명하느라 사용량도 낭비됩니다.
- 별도 API 키 이중 결제 없이 로컬 공식 CLI만으로 AI끼리 역할을 나눠 협업하게 하는 것이 목표입니다.

## 현재 구현 상태
- **백엔드 (Stage 0~3 완료):** 라이브 CLI 호출을 제외한 자동화 테스트 67개 통과.
  - `claude` · `agy` 비대화형 러너, LangGraph 12노드 파이프라인(체크포인트 · 일시정지 · 재개), 4단계 자율 모드(`request_review` / `default` / `auto` / `turbo`), FastAPI + SSE 서버
  - 파이프라인은 Python `MemoryStore`(단일 기록자)로 직접 기억을 기록합니다. `mcp_server/`는 독립 실행형 stdio MCP 서버로 구현되어 단위 테스트까지 마쳤습니다.
- **Stage 4 (진행 중):** 실제 `claude` + `agy` 5단계 라이브 검증, `SKILL.md` 패키지 작성
- **웹 대시보드 UI:** 보류(`Later`, 개인 확장)

## 설계 방향 (ADR-0004)
- 워크플로를 4개 역할 슬롯(조사자 · 기획자 · 구현자 · 검토자)으로 두고, `claude`·`agy`는 실측 검증 어댑터로 제공하며 다른 CLI로 교체할 수 있게 설계합니다.
- 3개 이상의 AI로 확장할 때는 1:1 대화 대신 프로젝트 내 `.ai_workspace/`를 중앙 칠판으로 쓰고, 호스트 지휘자 1명만 기록합니다. 이 구조는 설계 결정이며 구현은 Stage 4~5 작업입니다.

## 프로젝트 문서
- [설계 청사진](docs/design-blueprint.md)
- [1차 상세 아키텍처 (v1)](docs/architecture-v1.md)
- [기술 근거 조사 및 실측 보고서](docs/research/01-technical-evidence.md)
- [ADR-0001: 핵심 아키텍처 결정 기록](docs/adr/0001-core-architecture.md)
- [ADR-0002: 개인용 Gemini CLI 지원 종료에 따른 agy 전환](docs/adr/0002-gemini-cli-to-agy.md)
- [ADR-0003: MCP 기억 서버 주입 방식 (agy 전역 등록 + claude strict)](docs/adr/0003-agy-mcp-registration.md)
- [ADR-0004: 범용 멀티 AI 스킬(SKILL.md) 피벗 및 중앙 거점(Hub) 협업 구조](docs/adr/0004-skill-pivot-and-hub-architecture.md)

## 개발 로드맵
- [x] **0단계:** 문제 정의, 설계 인터뷰, 초기 청사진 및 ADR-0001 작성
- [x] **1단계 (CLI 러너 & MCP 서버):** `claude` · `agy` 비대화형 러너(stream-json)와 로컬 MCP 기억 서버 구현
- [x] **2단계 (LangGraph 파이프라인):** 12노드 파이프라인, FakeRunner, GitHub Actions CI
- [x] **3단계 (FastAPI 서버):** SSE 스트리밍, 4단계 자율 모드, 확장 API
- [ ] **4단계 (스킬 Pivot):** `agentskills.io` 호환 `SKILL.md` + `references/` 패키지, 실제 `claude` + `agy` 5단계 라이브 검증
- [ ] **Later:** 로컬 웹 대시보드 (개인 확장)
- [ ] **5단계 (고급 협업 확장):** 역할 슬롯 어댑터 교체, 3개 이상 AI 중앙 칠판(`.ai_workspace/`) 협업

## 라이선스
[MIT License](LICENSE)
