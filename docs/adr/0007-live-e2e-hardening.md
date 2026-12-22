# ADR-0007: 실제 2-CLI 완주 검증에서 발견해 확정한 실전 안전장치

- **상태:** 확정 (Accepted)
- **작성일:** 2026-12-11
- **관련 문서:** [02. 실제 CLI 라이브 E2E 검증 보고서](../research/02-live-e2e-verification.md) · [현행 아키텍처](../architecture.md) · [ADR-0004](0004-skill-pivot-and-hub-architecture.md)

## 배경 (왜 이 결정이 필요했는가)
가짜 실행기(`FakeRunner`) 기반 단위·통합 테스트 67개를 모두 통과한 뒤, 실제 PC에 설치된 `claude`(2.1.337)와 `agy`(1.5.25)로 5단계 전체 파이프라인을 처음 돌렸습니다. 그런데 모의 테스트에서는 전혀 보이지 않던 실전 연동 문제 3가지가 한꺼번에 드러났습니다.

1. **권한 승인 무한 반복:** 사용자가 `Bash` 실행을 승인해 권한 모드를 `acceptEdits`로 넓혔는데도 `claude`가 `Bash`를 계속 거부해 승인 카드가 4회 반복됐습니다.
2. **`agy` 읽기 전용 모드의 조용한 빈 응답:** `agy --mode plan` 검토자가 스스로 `pytest` 셸 명령을 실행하려다 차단되자, 결과 상태는 `status="SUCCESS"`인데 응답 본문(`response`)은 비어 있고 `denied_actions`만 채워진 채 끝났습니다. 오케스트레이터는 이를 단순 JSON 해석 실패로 오인했습니다.
3. **CLI 대체 전환 시 모델명·세션 ID 잔류:** 한도 초과로 `claude`에서 `agy`로 전환할 때 이전 단계의 `--model`(예: `sonnet`)과 `session_id`를 비우지 않으면 새 CLI가 잘못된 인자를 받아 실패할 위험이 있었습니다.

## 확정된 결정

### 1. 권한 승인 재시도 시 승인된 도구명 명시 전달 (`--allowedTools`)
- `permission_gate`에서 사용자가 거부된 도구(예: `Bash`)를 승인하면, 권한 모드만 넓히는 대신 승인된 `tool_name` 목록을 `ClaudeCliRunner`의 `--allowedTools`로 함께 넘깁니다.
- 전체 권한을 무작정 풀지 않고 사용자가 허락한 도구만 좁게 열어 반복 승인 루프를 제거합니다.

### 2. `agy` 읽기 전용 단계의 3중 방어
- **파서 보강 (`agy_runner.py`):** 결과 JSON의 `denied_actions` 배열을 `permission_denials`로 정규화해 빈 응답이 조용히 묻히지 않게 합니다.
- **프롬프트 명시 (`nodes.py` · `SKILL.md`):** 읽기 전용 검토·조사 프롬프트에 "셸 명령 실행 금지, 파일 읽기만으로 판단"을 분명히 적습니다.
- **출력 형식 강제 (`--json-schema`):** 검토(`review`) 단계에 `--json-schema`를 넘겨 빈 응답이나 형식 깨짐이 합격으로 오인되지 않게 막습니다.

### 3. CLI 대체 전환 시 모델·세션 정보 강제 초기화
- `fallback_gate`에서 한도 초과·인증 오류·시간 초과로 단계 담당 CLI를 바꿀 때, 해당 단계의 `role_models[stage]`와 `stage_sessions[stage]`를 반드시 비웁니다.
- 이 규칙은 Python 백엔드(`nodes.py`)와 마크다운 스킬(`skills/cli-orchestra/SKILL.md`, `references/cli-adapters.md`) 양쪽에 동시에 반영하고, 단위 테스트와 스킬 드라이런(429 시나리오) 모두로 검증했습니다.

## 검토 후 버린 대안
- *권한 거부 시 바로 `auto` 모드로 상향:* 사용자가 `Bash` 1건만 허용했는데 다른 위험 도구까지 모두 열려 보안 원칙에 어긋나므로 제외했습니다.
- *검토 실패 시 빈 응답을 경고로 넘기기:* 검토가 실제로 수행되지 않았는데 통과하면 합격 기준 검증 자체가 무의미해지므로, `passed === true` 외의 모든 경우를 실패로 처리합니다.

## 결과 (실측 개선 수치)
같은 샘플 과제(`multiply` 함수 + `test_multiply` 테스트 작성, 격리된 Git 저장소)를 수정 전후로 3회 비교한 결과([02-live-e2e-verification.md](../research/02-live-e2e-verification.md)):
- **최종 판정:** `accepted_with_issues` (검토 불합격) → **`completed` (검토 합격, 샘플 `pytest` 2 passed in 0.02s)**
- **토큰 사용량 (캐시 제외):** `52,317` → `32,225`. 캐시로 읽은 입력이 빠진 값이라 절감률로 쓰지 않음 (2026-12-22 정정)
- **사람 개입 횟수:** `6회` → **`3회` (-50%)**
- **전달서 압축:** `4,482자` → **`2,942자` (34.4% 압축)**
- **과거 실수 노트 적중:** `1건` (`troubleshooting_hits=1`)

## 구현 근거 및 검증
- **구현 커밋 · 이슈:** 이슈 `#15` · `#16`, 커밋 `548b9b5` · `64806c8` · `efa3a37`
- **핵심 파일:** `backend/app/runners/claude_runner.py`, `backend/app/runners/agy_runner.py`, `backend/app/graph/nodes.py`, `skills/cli-orchestra/SKILL.md`, `skills/cli-orchestra/references/cli-adapters.md`
- **자동 검증:** `backend/tests/test_runners.py`, `backend/tests/test_graph_workflow.py` (비라이브 80개 테스트 통과 + 스킬 드라이런 2종 통과)
