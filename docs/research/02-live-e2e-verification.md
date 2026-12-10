# 02. 실제 CLI 라이브 E2E 검증 보고서

- **작성일:** 2026-12-11
- **브랜치:** `fix/backend-fallback-and-memory`
- **목적:** FakeRunner 단위 테스트로는 드러나지 않는 실제 `claude` · `agy` 연동 문제를 라이브 실행으로 찾아 고치고, 수정 전후 지표를 비교합니다.

---

## 1. 검증 환경

| 항목 | 값 |
| :--- | :--- |
| OS | Windows |
| `claude` | `2.1.337` (`plan` · `build` 단계, sonnet) |
| `agy` | `1.5.25` (네이티브 `.exe`, `research` · `review` 단계) |
| 승인 모드 | `approval_mode="default"` |
| 대상 프로젝트 | 격리된 임시 git 저장소 (`calc.py` + `test_calc.py`) |
| 과제 | `multiply(a: int, b: int) -> int` 추가 및 `test_multiply` 작성 |

---

## 2. 라이브 실행 3회 결과 (수정 전후 비교)

| 항목 | Run #1 (수정 전) | Run #2 (`--allowedTools` + `review --json-schema` 적용) | Run #3 (`denied_actions` 파싱 + 읽기 전용 무셸 지시 적용) |
| :--- | :--- | :--- | :--- |
| `status` | `accepted_with_issues` | `accepted_with_issues` | **`completed`** |
| `duration_ms` | 83,682 | 95,049 | 84,161 |
| `total_tokens` | 52,317 | 51,349 | **32,225 (Run #1 대비 -38.4%)** |
| `human_interventions` | 6 | 4 | **3 (Run #1 대비 -50%)** |
| `permission_request` (Bash) | 4회 반복 | 2회 | — |
| `review_result` | `passed=False` (JSON 해석 실패 2회) | 빈 응답 (아래 원인 참조) | **`{"passed": True, "issues": []}`** |
| `troubleshooting_hits` | — | — | 1 |
| 전달서 압축 | — | — | `raw_chars` 4,482 → `compacted_chars` 2,942 (34.4% 감소) |
| 샘플 `pytest` | exit `0` | — | exit `0` (`2 passed in 0.02s`) |

- Run #2의 `review` 빈 응답 원인: `agy --mode plan`이 `run_command`(`pytest`)를 실행하려다 차단되어 `response`는 빈 문자열, `denied_actions`만 채워진 채 종료됐습니다.
- Run #3에서 `.ai_workspace/`의 status · context · acceptance criteria · `ADR-0001`이 실제로 기록된 것을 확인했습니다.
- 소요 시간(`duration_ms`)은 세 번 모두 83~95초 범위로, 이번 수정의 효과는 시간이 아니라 토큰 · 사람 개입 · 최종 판정에서 나타났습니다.

---

## 3. 라이브 실행으로 발견해 코드에 반영한 교훈

(코드 수정과 `SKILL.md` 패키지에 반영됨)

1. **`acceptEdits`만으로는 `Bash`가 열리지 않습니다.**
   - `permission_gate`가 권한 모드를 `acceptEdits`로 넓혀도 Claude Code는 `Bash`를 계속 차단해 승인 카드가 반복됐습니다.
   - 승인된 `tool_name`을 `--allowedTools`로 함께 전달하자 반복 거부 루프가 사라졌습니다 (`permission_request` 4회 → 2회 → Run #3에서 사람 개입 3회).
2. **`agy --mode plan`은 셸 실행을 시도하면 조용히 빈 응답으로 끝납니다.**
   - `status="SUCCESS"`, 빈 `response`, 채워진 `denied_actions`로 종료되어 "JSON 해석 실패"처럼 보였습니다.
   - 읽기 전용 검토자에게 셸 명령 금지를 명시하고, `--json-schema`를 전달하며, `AgyCliRunner`가 `denied_actions`를 `permission_denials`로 파싱하도록 하자 완전히 해결됐습니다.
3. **같은 단계 재시도는 세션을 재사용하고, CLI를 바꾸면 반드시 비웁니다.**
   - 같은 단계의 `--resume`(`stage_sessions`), `--safe-mode`, `--tools Read,Glob,Grep` 조합이 토큰 비용을 제한합니다.
   - `fallback_gate`에서 CLI를 전환할 때는 `role_models[stage]`와 `stage_sessions[stage]`를 모두 지워야 합니다. 그렇지 않으면 `claude`의 모델명과 세션 ID가 `agy`로 넘어갑니다.

---

## 4. 자동 테스트 상태 (수정 후)

| 명령 | 결과 |
| :--- | :--- |
| `ruff check .` | 통과 (문제 0건) |
| `pytest -q -m "not live"` | 78 passed, 1 deselected |
