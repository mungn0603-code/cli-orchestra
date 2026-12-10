# cli-orchestra

추가 API 결제 없이, 이미 구독 중인 **로컬 공식 AI 터미널 도구(Claude Code · Antigravity CLI `agy`)**를 **LangGraph**와 **로컬 MCP 기억 서버**로 묶어 한 화면에서 지휘·관찰·개입하는 개인용 멀티 AI 협업 대시보드입니다.

## 왜 만들었는가
- 월정액 AI를 쓰면서 여러 세션을 오가며 사람이 직접 복사·붙여넣기로 대화를 중계하면 시간도 오래 걸리고, 맥락을 매번 다시 설명하느라 사용량도 낭비됩니다.
- 별도 API 키 이중 결제 없이 로컬 공식 CLI만으로 AI끼리 역할을 나눠 협업하게 하고, 사용자는 **쉬운 요약 카드와 장단점 선택 화면**으로 과정만 관찰·개입할 수 있도록 설계했습니다.

## 핵심 특징
- **월정액 CLI 전용 어댑터:** Claude Code(`claude`) · Antigravity CLI(`agy`)를 표준 어댑터로 연결 (추후 다른 CLI · API 확장 가능)
- **LangGraph 단일 지휘 엔진:** 상태 저장(체크포인트) · 일시정지 · 재개와 4단계 자율 모드(`request_review` / `default` / `auto` / `turbo`) 지원
- **사전 벤치마킹 + '왜' 중심 기획:** 구현 전 최고 사례 조사와 과거 실수 노트 선조회를 거치고, 기획 AI가 이유('왜')와 합격 기준을 정의해 사용자 승인을 받음
- **로컬 MCP 공통 기억 서버:** 진행 상태 · 컨텍스트 요약 · 설계 결정 기록(ADR) · 실수 노트를 마크다운과 SQLite 검색 인덱스로 관리해 모든 CLI가 공유
- **사용량 한도 이어달리기:** 한쪽 CLI가 5시간 한도에 도달해도 LangGraph가 상태를 보존하고, 대시보드에서 남은 CLI로 이어갈 수 있도록 제안

## 프로젝트 문서
- [설계 청사진](docs/design-blueprint.md)
- [1차 상세 아키텍처 (v1)](docs/architecture-v1.md)
- [기술 근거 조사 및 실측 보고서](docs/research/01-technical-evidence.md)
- [ADR-0001: 핵심 아키텍처 결정 기록](docs/adr/0001-core-architecture.md)
- [ADR-0002: 개인용 Gemini CLI 지원 종료에 따른 agy 전환](docs/adr/0002-gemini-cli-to-agy.md)
- [ADR-0003: MCP 기억 서버 주입 방식 (agy 전역 등록 + claude strict)](docs/adr/0003-agy-mcp-registration.md)

## 개발 로드맵
- [x] **0단계:** 문제 정의, 설계 인터뷰, 초기 청사진 및 ADR-0001 작성
- [x] **1단계 (근거 조사 & 상세 설계):** LangGraph 체크포인트 · Claude/`agy` 비대화형 인터페이스 · MCP 서버 규격 실측 검증 및 상세 설계 완료 (ADR-0002 포함)
- [ ] **2단계 (1차 MVP 구현):** 순서도형 핵심 파이프라인 + 로컬 MCP 기억 서버 + 로컬 웹 대시보드 + 성과 지표 집계
- [ ] **3단계 (고급 협업 확장):** 역할 팀형 · 자유 토론형 모드 추가, 역할별 모델 추천 고도화 및 사용 평가 반영
