#!/usr/bin/env python3
"""Direct stdlib HTTP client for local OmniRoute (free-reasoning / free-fast / free-auto).

Works even if the MCP bridge disconnected after a server restart.
Reads OMNIROUTE_API_KEY from environment, OMNIROUTE_ENV_FILE, or ~/.omniroute/.env
without ever printing or logging secrets.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
RESEARCH_ENGINE = REPO_ROOT / "scripts" / "research_engine.py"
DEFAULT_ENV_PATH = pathlib.Path("~/.omniroute/.env")
DEFAULT_ENDPOINT = "http://127.0.0.1:20128/v1/chat/completions"


def configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def load_api_key() -> str:
    key = os.environ.get("OMNIROUTE_API_KEY", "").strip()
    if key:
        return key
    env_override = os.environ.get("OMNIROUTE_ENV_FILE", "").strip()
    env_path = pathlib.Path(env_override).expanduser() if env_override else DEFAULT_ENV_PATH.expanduser()
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "OMNIROUTE_API_KEY":
                return v.strip().strip('"').strip("'")
    return ""


def extract_reply(resp_data: dict) -> tuple[str, str]:
    """Return (text, source_field) safely handling reasoning_content-only responses."""
    choices = resp_data.get("choices") or []
    if not choices:
        return "", "empty"
    msg = choices[0].get("message") or {}
    raw_content = msg.get("content")
    if isinstance(raw_content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in raw_content
        ).strip()
    else:
        content = str(raw_content or "").strip()
    if content:
        return content, "content"
    reasoning = str(msg.get("reasoning_content") or "").strip()
    if reasoning:
        return reasoning, "reasoning_content"
    return "", "empty"


def fetch_lead_brief(lead_id: str) -> str:
    res = subprocess.run(
        [sys.executable, str(RESEARCH_ENGINE), "brief", "--lead", lead_id],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to generate brief for {lead_id}: {res.stderr.strip()}")
    return res.stdout.strip()


def call_chat(
    endpoint: str,
    api_key: str,
    combo: str,
    messages: list[dict],
    max_tokens: int,
    temperature: float,
    timeout: int,
) -> dict:
    body = json.dumps(
        {
            "model": combo,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": messages,
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    parsed_u = urllib.parse.urlsplit(endpoint)
    if parsed_u.scheme not in ("http", "https") or not parsed_u.netloc:
        raise ValueError(f"Unsupported endpoint URL scheme: {endpoint!r}")
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", errors="replace"))


def main() -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description="Direct OmniRoute HTTP client")
    parser.add_argument("--combo", default="free-reasoning", help="OmniRoute combo/model name")
    parser.add_argument("--system", default="", help="Optional system prompt")
    inp = parser.add_mutually_exclusive_group(required=True)
    inp.add_argument("--prompt", help="Inline user prompt")
    inp.add_argument("--prompt-file", type=pathlib.Path, help="Read user prompt from UTF-8 file")
    inp.add_argument("--stdin", action="store_true", help="Read user prompt from stdin")
    parser.add_argument("--lead", default="", help="Optional L### lead ID to prepend compact brief")
    parser.add_argument("--max-tokens", type=int, default=2000)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON output with indent=2")
    parser.add_argument("--json", action="store_true", help="Print structured JSON result")
    args = parser.parse_args()

    if args.prompt is not None:
        prompt_text = args.prompt
    elif args.prompt_file is not None:
        prompt_text = args.prompt_file.read_text(encoding="utf-8")
    else:
        prompt_text = sys.stdin.read()

    if args.lead.strip():
        brief = fetch_lead_brief(args.lead.strip())
        prompt_text = f"### Context Brief ({args.lead.strip()})\n{brief}\n\n### Task\n{prompt_text}"

    messages: list[dict] = []
    if args.system.strip():
        messages.append({"role": "system", "content": args.system.strip()})
    messages.append({"role": "user", "content": prompt_text})

    api_key = load_api_key()
    try:
        resp_data = call_chat(
            args.endpoint,
            api_key,
            args.combo,
            messages,
            args.max_tokens,
            args.temperature,
            args.timeout,
        )
    except urllib.error.HTTPError as exc:
        err = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"[HTTP {exc.code}] {err}", file=sys.stderr, flush=True)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] OmniRoute unreachable: {exc}", file=sys.stderr, flush=True)
        return 1

    text, source = extract_reply(resp_data)
    model_used = resp_data.get("model", args.combo)
    if args.json:
        print(
            json.dumps(
                {
                    "model_used": model_used,
                    "source_field": source,
                    "text": text,
                    "usage": resp_data.get("usage"),
                },
                ensure_ascii=False,
                indent=2 if args.pretty else None,
                separators=None if args.pretty else (",", ":"),
            ),
            flush=True,
        )
    else:
        print(f"MODEL: {model_used} (field={source})", flush=True)
        print(text, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
