# ADR-0003: MCP 기억 서버 주입 방식 — `agy` 전역 1회 등록 + `claude --strict-mcp-config`

- **상태:** 부분 갱신 (Accepted → [ADR-0006](0006-reliability-session-diet-and-demo-mode.md)에서 파이프라인 단일 기록자 원칙 확정; `mcp_server/`는 독립 실행 선택 서버로 유지)
- **작성일:** 2026-12-10
- **관련 문서:** [ADR-0002](0002-gemini-cli-to-agy.md), [현행 아키텍처](../architecture.md)

## 배경 (왜 이 결정이 필요한가)
두 CLI 모두 로컬 MCP 기억 서버(`mcp_server/server.py`)를 써야 한다. 그런데 주입 방식이 다르다.

- `claude`는 호출마다 `--mcp-config <configs...>`로 설정 파일을 넘길 수 있고, `--strict-mcp-config`를 붙이면 그 파일에 적힌 서버만 쓴다. 두 플래그 모두 로컬 `claude --help`에서 확인했다.
- `agy`는 `agy mcp` 하위 명령으로 서버를 등록한다(ADR-0002 실측). 호출마다 설정 파일을 넘기는 플래그는 확인하지 못했다.

Stage 1 리뷰에서 `--mcp-config`가 가변 인자라서 뒤에 오는 위치 인자(프롬프트)까지 설정 경로로 삼키는 문제도 확인했다. 이 문제는 프롬프트를 stdin으로 넘기도록 바꿔서 해결했다.

## 확정된 결정
- **`claude`:** 호출마다 `--mcp-config <repo>/…json --strict-mcp-config`를 붙인다(`RunOptions.mcp_config_path`가 있을 때). 사용자 전역·프로젝트 MCP 설정이 섞이지 않으므로 노드마다 같은 도구 집합이 보장된다.
- **`agy`:** 설치 시 **전역으로 1회** 등록하고 러너는 MCP 플래그를 넘기지 않는다.
  - 등록 명령 (`agy mcp add --help` 실측 확인 — 플래그는 `<name>` 앞에, `-`로 시작하는 인자 앞에는 `--` 사용):
    ```powershell
    agy mcp add --env CLI_ORCHESTRA_ALLOWED_ROOT=<allowed_root> --env PYTHONPATH=<repo> cli-orchestra-memory -- <repo>/.venv/Scripts/python.exe -m mcp_server.server
    ```
- **공통:** 서버는 저장소 기준 절대경로 vault(`<repo>/memory_vault`)를 쓰고, `project_dir` 인자는 `CLI_ORCHESTRA_ALLOWED_ROOT`(기본: 저장소의 상위 폴더) 아래의 실존 디렉터리만 허용한다. 따라서 어느 CLI가 어느 cwd에서 서버를 띄워도 같은 기억을 보고 같은 경계를 지킨다.

## 검토 후 버린 대안
- *`agy`도 호출마다 임시 설정 주입:* 해당 플래그를 확인하지 못했고, 전역 설정 파일을 매번 덮어쓰면 동시 실행 시 경쟁 조건이 생긴다.
- *`claude`도 전역 등록(`claude mcp add`):* 사용자의 다른 MCP 서버가 섞여 노드별 도구 집합이 실행 환경마다 달라진다. `--strict-mcp-config`로 격리하는 편이 재현성이 높다.

## 결과
- **장점:** `claude`는 호출 단위로 격리되어 재현된다. `agy`는 설정 단계를 한 번만 거치면 된다.
- **비용:** `agy` 쪽은 사용자의 다른 전역 MCP 서버와 섞일 수 있다. 검토 노드 결과가 이상하면 `agy mcp list`부터 확인한다.
