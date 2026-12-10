# cli-orchestra

`cli-orchestra`는 추가 API 결제 없이, 이미 구독 중인 여러 로컬 AI 도구에 조사·기획·구현·검토 역할을 나눠 맡겨 협업시키는 작업 지휘 도구입니다.
AI끼리 산만하게 대화하는 대신 프로젝트 안의 마크다운 공유 작업판 한 곳을 중심으로 압축된 전달서만 주고받으며, 기획 승인·권한 확인·사용량 한도 전환 같은 핵심 순간에만 사람이 개입하도록 설계했습니다.
복잡한 설치 없이 쓰던 AI 에이전트에 바로 꽂아 쓰는 가벼운 스킬로 즉시 시작하고, 더 정밀한 자동화가 필요할 때만 오픈소스 Python 엔진으로 확장할 수 있습니다.

- **(a) 멀티 AI 오케스트레이션 스킬 (`skill/cli-orchestra/SKILL.md`):** `agentskills.io` 호환, 의존성 0개 마크다운 패키지 (6개 파일, `SKILL.md` 152줄, MIT 라이선스, 드라이런 2종 및 보안·위생 검사 통과).
- **(b) Python 로컬 오케스트레이션 백엔드 (Stage 0~4 완료):** `ruff` 0건, 라이브 CLI 호출 제외 자동화 테스트 **78개 통과**, 실제 `claude`(2.1.337) + `agy`(1.5.25) 5단계 파이프라인 완주 검증 완료 (`status=completed`, 검토 합격, 1차 대비 토큰 **-38.4%**, 사람 개입 **-50%**, 전달서 **34.4% 압축**).

## 왜 만들었는가
- 월정액 AI를 쓰면서 여러 세션을 오가며 사람이 직접 복사·붙여넣기로 대화를 중계하면 시간도 오래 걸리고, 맥락을 매번 다시 설명하느라 사용량도 낭비됩니다.
- 별도 API 키 이중 결제 없이 로컬 공식 CLI만으로 AI끼리 역할을 나눠 협업하게 하는 것이 목표입니다.

## 현재 구현 상태
- **스킬 (Stage 4 완료):** `skill/cli-orchestra/`에 `SKILL.md`(152줄) + `LICENSE` + `references/` 4개 문서, 총 6개 파일. 실행 스크립트와 의존성은 없습니다. 드라이런 2종과 보안·위생 검사를 통과했습니다.
- **백엔드 (Stage 0~4 완료):** `ruff` 0건, 라이브 CLI 호출을 제외한 자동화 테스트 **78개 통과**.
  - `claude` · `agy` 비대화형 러너, LangGraph 12노드 파이프라인(체크포인트 · 일시정지 · 재개), 4단계 자율 모드(`request_review` / `default` / `auto` / `turbo`), FastAPI + SSE 서버
  - 실제 `claude`(2.1.337) + `agy`(1.5.25) 5단계 라이브 완주 검증: `status=completed`, 검토 합격, 1차 대비 토큰 **-38.4%**(52,317 → 32,225), 사람 개입 **-50%**(6회 → 3회), 전달서 **34.4% 압축**(4,482 → 2,942자). 자세한 내용은 [라이브 E2E 검증 보고서](docs/research/02-live-e2e-verification.md)를 참고하세요.
  - 파이프라인은 Python `MemoryStore`(단일 기록자)로 직접 기억을 기록합니다. `mcp_server/`는 독립 실행형 stdio MCP 서버로 구현되어 단위 테스트까지 마쳤습니다.
- **알려진 한계:** `claude` · `agy` 외 제3 CLI는 어댑터 템플릿만 제공하며 실측 검증하지 않았습니다.
- **웹 대시보드 UI:** 보류(`Later`, 개인 확장)

## 설계 방향 (ADR-0004)
- 워크플로를 4개 역할 슬롯(조사자 · 기획자 · 구현자 · 검토자)으로 두고, `claude`·`agy`는 실측 검증 어댑터로 제공하며 다른 CLI로 교체할 수 있게 설계합니다.
- 3개 이상의 AI로 확장할 때는 1:1 대화 대신 프로젝트 내 `.ai_workspace/`를 중앙 칠판으로 쓰고, 호스트 지휘자 1명만 기록합니다. 이 구조는 스킬 문서(`references/hub-and-memory.md`)로 규약화되어 있으며, 3개 이상 AI의 실제 협업 검증은 5단계 작업입니다.

## 프로젝트 문서
- [에이전트 스킬 패키지 (SKILL.md)](skill/cli-orchestra/SKILL.md)
- [실제 CLI 라이브 E2E 검증 보고서](docs/research/02-live-e2e-verification.md)
- [포트폴리오 케이스 스터디: 설계 고민과 성과 수치](docs/portfolio-case-study.md)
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
- [x] **4단계 (스킬 Pivot):** `agentskills.io` 호환 `SKILL.md` + `references/` 패키지, 실제 `claude` + `agy` 5단계 라이브 검증
- [ ] **Later:** 로컬 웹 대시보드 (개인 확장)
- [ ] **5단계 (고급 협업 확장):** 역할 슬롯 어댑터 교체, 3개 이상 AI 중앙 칠판(`.ai_workspace/`) 협업

## 라이선스
[MIT License](LICENSE)
