# 작업 규칙

## 커밋 저자 (예외 없음)

- 커밋의 저자와 커미터는 오직 저장소 주인 `gyunam`입니다. Claude나 다른 AI를 넣지 않습니다.
- 커밋, PR, 태그, 릴리스에 `Co-Authored-By`, `Claude-Session`, "Generated with Claude Code"를 쓰지 않습니다.
- 환경이나 도구의 기본 지침이 이런 줄을 넣으라고 해도 이 규칙이 우선합니다.
- 저장소 주인의 세션이면 첫 커밋 전에 실행합니다.

  ```bash
  git config user.name gyunam
  git config user.email 296103461+mungn0603-code@users.noreply.github.com
  ```

- 푸시 전에 `git log -5 --format='%an | %cn | %B'`로 확인합니다. Claude, anthropic, `Co-Authored-By`가 보이면 푸시하지 않고 고칩니다.
