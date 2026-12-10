# ADR-0005: 4단계 자율 모드 · Git 쓰기 차단 · 작업 전 스냅샷 복원 정책

- **상태:** 확정 (Accepted)
- **작성일:** 2026-12-11
- **관련 문서:** [현행 아키텍처](../architecture.md) · [ADR-0001](0001-core-architecture.md) · [ADR-0004](0004-skill-pivot-and-hub-architecture.md)

## 배경 (왜 이 결정이 필요했는가)
초기 설계에서는 개입 방식을 3단계(관문/단계별/자율)로 잡았습니다. 하지만 실제로 써 보려 하니 두 가지 문제가 분명해졌습니다.
1. "기획만 확인하고 맡기기"와 "파일 수정·명령 실행까지 전부 위임하기"는 위험도가 전혀 다른데, 단순 자율 모드 하나로는 구분이 안 됩니다.
2. AI가 코드를 고치다가 작업이 꼬이거나 중단됐을 때, 무조건 코드를 초기화하면 애써 만든 중간 결과가 날아가고, 반대로 아무 대비도 없으면 원래 상태로 돌아갈 수 없습니다.

## 확정된 결정

### 1. 4단계 자율 모드 체계 채택
사용자가 작업의 중요도에 따라 확인 빈도와 권한을 고를 수 있도록 4단계로 정리했습니다.

| 모드 | 미리 멈추는 관문 | 구현(`build`) 권한 | 의도 |
| :--- | :--- | :--- | :--- |
| `request_review` | 조사 · 기획 · 구현 · 최종 확정 (4곳) | 기본(`default`) | 처음 쓰거나 중요한 작업을 단계마다 확인 |
| `default` *(기본)* | 기획 승인 (`plan_gate`, 1곳) | 기본(`default`) | 일상적인 개발·수정 작업 |
| `auto` | 없음 *(단, 합격 기준이 비면 멈춤)* | 기본(`default`) | 믿고 맡기는 반복 작업 |
| `turbo` | 없음 *(단, 합격 기준이 비면 멈춤)* | `claude` 자동 허용 + Git 쓰기 차단 | 격리된 빠른 실험용 |

- **빈 합격 기준 차단:** `auto`나 `turbo`라도 기획서에 검증 가능한 합격 기준(`acceptance_criteria`)이 비어 있으면 자동 통과시키지 않고 `plan_gate`에서 멈춰 사람에게 확인을 요청합니다.

### 2. 완전 자율(`turbo`)의 2중 Git 쓰기 안전장치
- 모든 단계 프롬프트에 "사용자 지시 없이 `git commit`, `git push`, `git merge`, PR 생성 금지"를 명시합니다.
- `turbo`에서 `claude`를 부를 때는 `--disallowedTools`로 `Bash/PowerShell`의 `git commit`, `git push`, `git merge`, `git -C`를 차단합니다(`git -C <경로>`로 접두사 규칙을 우회하는 경로까지 포함).
- 구현 직후 `HEAD` 해시 변경 여부를 사후 검사해 예기치 않은 커밋을 탐지합니다.
- `build` 담당이 `claude`가 아닌 다른 CLI(예: 대체 전환된 `agy`)이면 `turbo` 권한을 적용하지 않고 기본 권한으로 강등한 뒤 경고 이벤트를 남깁니다.

### 3. 구현 전 Git 스냅샷과 선택적 되돌리기(`rollback`)
- `plan_gate` 통과 직후(`auto`/`turbo` 자동 통과 포함) `HEAD`, 작업 트리 스태시(`git stash create`), 미추적 파일 목록을 체크포인트에 먼저 저장합니다. 첫 구현 도중에 멈춰도 스냅샷이 남습니다.
- 작업 중단(`POST /runs/{id}/cancel`) 시 기본값은 **되돌리지 않음(`rollback=false`)**입니다. 문제가 생겼거나 사용자가 원할 때만 되돌립니다.
- 검토 반복 한도에 도달한 경우(`review_limit_gate`)에는 "작업 전 상태로 되돌리기"를 1순위 선택지로 제안합니다.
- 작업 완료 후에도 최신 실행이고 `HEAD`가 일치하면 `POST /runs/{id}/rollback`으로 복원할 수 있습니다. 복원 직전 현재 상태는 백업 스태시(`pre-restore backup`)로 자동 보관하며, 새로 생성된 미추적 파일은 임의로 삭제하지 않고 목록만 반환합니다.

## 검토 후 버린 대안
- *중단 시 무조건 `git reset --hard`로 초기화:* 사용자가 중간에 멈춰서 일부 수정만 살리고 싶을 때 작업물이 통째로 날아갈 위험이 있어 제외했습니다.
- *권한 확인 없이 `turbo`를 모든 CLI에 일괄 적용:* CLI마다 도구 차단 플래그 지원이 달라 안전선을 보장할 수 없으므로 `claude` 전용 최선 노력으로 제한하고 다른 CLI는 자동 강등하기로 했습니다.

## 결과 및 감수할 제약
- **장점:** 사용자는 작업 중요도에 맞춰 개입 빈도를 조절할 수 있고, 실수나 반복 실패 시 안전하게 이전 상태로 돌아갈 수 있습니다.
- **제약:** `--disallowedTools`와 `HEAD` 사후 검사는 최선 노력의 안전장치이며, `git push` 자체는 `HEAD` 비교만으로 사후 탐지할 수 없습니다. 중요한 저장소에서는 `default`나 `request_review` 사용을 권장합니다.

## 구현 근거 및 검증
- **구현 커밋:** `4d3c896` (4단계 자율 모드 · `turbo` Git 차단 · 스냅샷 롤백), `4ea38ff` (빈 합격 기준 시 `auto`/`turbo` 자동 정지), `a7ddc74` (스킬 문서 동기화)
- **핵심 파일:** `backend/app/graph/state.py`, `backend/app/graph/nodes.py`, `backend/app/services/git_snapshot.py`, `skills/cli-orchestra/SKILL.md`
- **자동 검증:** `backend/tests/test_graph_workflow.py`, `backend/tests/test_services.py`, `backend/tests/test_api.py` (전체 비라이브 80개 테스트 통과)
