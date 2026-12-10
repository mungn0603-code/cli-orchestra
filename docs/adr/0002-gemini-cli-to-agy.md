# ADR-0002: 개인용 Gemini CLI 지원 종료에 따른 Antigravity CLI (`agy`) 어댑터 전환

- **상태:** 확정 (Accepted)
- **작성일:** 2026-12-10
- **관련 문서:** [ADR-0001](0001-core-architecture.md), [01-technical-evidence.md](../research/01-technical-evidence.md)

## 배경 (왜 변경이 필요했는가)
초기 청사진에서는 `claude`와 구형 `gemini` CLI(`@google/gemini-cli`)를 1차 연결 대상으로 잡았습니다. 그러나 구현 전 로컬 실측 검증에서 Google 개인 계정으로 로그인한 `gemini -p`를 실행한 결과, 아래와 같은 공식 종료 오류(종료 코드 `1`)가 발생했습니다.

> `This client is no longer supported for Gemini Code Assist for individuals. To continue using Gemini, please migrate to the Antigravity suite of products`

Google이 개인용 구독 계정의 터미널 도구를 **Antigravity CLI (`agy`)**로 통합하면서 구형 `gemini` CLI는 Google Cloud / Enterprise 프로젝트 ID 환경에서만 동작하도록 변경되었기 때문입니다.

## 확정된 결정
- **결정:** 1차 Gemini 계열 CLI 어댑터를 구형 `gemini`에서 공식 후속 도구인 **Antigravity CLI (`agy`)**로 전환한다.
- **실측 근거:** 로컬에 설치된 `agy` (`1.5.25`)에서 `-p`, `--output-format json / stream-json`, `--mode plan`, `--json-schema`, `agy mcp`, `agy usage` 지원을 확인했고, 실제 비대화형 호출(`agy -p "Reply with exactly: OK" --output-format json`)이 `3.26s`, 종료 코드 `0`, 토큰 사용량 메타데이터 포함으로 정상 응답함을 검증했다.
- **버린 대안:**
  - *Google Cloud 프로젝트 결제 연동으로 구형 `gemini` CLI 유지:* 추가 과금 없이 개인 월정액만 사용한다는 핵심 목표에 어긋나 제외.

## 결과
- **장점:** 추가 비용 0원 원칙을 유지하면서 두 공식 CLI(`claude` + `agy`) 모두 비대화형 JSON·읽기 전용 모드(`plan`)·MCP 연결을 실측 검증한 상태로 Stage 1에 진입할 수 있다.
- **확장성:** 실행 계층이 `CliRunner` 어댑터로 분리되어 있으므로 향후 기업용 `gemini` CLI나 `codex` CLI가 필요해져도 어댑터 파일 하나만 추가하면 된다.
