"""`python -m backend.app [--port 8765] [--no-browser]`: start the local API server."""

from __future__ import annotations

import argparse
import os
import secrets
import threading
import webbrowser
from pathlib import Path

import uvicorn

from backend.app.main import TOKEN_ENV, create_app
from mcp_server.store import REPO_ROOT

MIN_TOKEN_LENGTH = 16


def _read_env_file(path: Path) -> dict[str, str]:
    """Minimal KEY=VALUE parser (comments, `export `, matching quotes); no python-dotenv."""
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def resolve_token(env_file: Path | None = None) -> tuple[str, bool]:
    """(token, generated). Env var first, then <repo>/.env; a fixed token needs >= 16 chars."""
    value = os.environ.get(TOKEN_ENV, "").strip()
    if not value:
        value = _read_env_file(env_file or REPO_ROOT / ".env").get(TOKEN_ENV, "").strip()
    if value:
        if len(value) < MIN_TOKEN_LENGTH:
            raise ValueError(f"{TOKEN_ENV} must be at least {MIN_TOKEN_LENGTH} characters")
        return value, False
    return secrets.token_urlsafe(32), True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m backend.app")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)

    token, generated = resolve_token()
    app = create_app(token=token)
    url = f"http://127.0.0.1:{args.port}/docs#token={token}"
    print(f"cli-orchestra: {url}")
    if generated:
        print(f"(임시 토큰입니다. 고정하려면 .env에 {TOKEN_ENV}=... 를 넣으세요.)")
    if not args.no_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()  # after the server is up
    uvicorn.run(app, host="127.0.0.1", port=args.port, loop="asyncio", access_log=False)


if __name__ == "__main__":
    main()
