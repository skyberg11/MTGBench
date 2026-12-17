"""Player backend that runs each episode as a headless Claude Code session.

A models.json entry with ``"backend": "claude-code"`` plays through the
``claude`` CLI (``claude -p``) instead of an OpenAI-compatible endpoint, so
a model can be measured inside the Claude Code harness, with its system
prompt, under the user's own Claude login. Each episode is one Claude Code
session: the first turn starts it and later turns resume it, so the CLI keeps
the conversation instead of the benchmark resending it.

Example entry::

    "opus-claude-code-medium": {
      "backend": "claude-code",
      "model_name": "claude-opus-5-5",
      "effort": "medium"
    }

Optional fields: ``effort`` (passed to ``--effort``), ``workdir`` (directory
the sessions run in; defaults to a fresh temporary directory), ``timeout``
(seconds per turn, default 600) and ``extra_args`` (list of further CLI
arguments).

Built-in tools, MCP servers and user customizations are turned off, and the
session runs in an empty directory, so the model cannot read the datasets or
search the web for answers. Results from this backend measure the model
inside Claude Code and are not directly comparable with API runs.

The resumed session keeps the model's full earlier replies, so with --CoT the
model sees its own past reasoning, which API players have stripped from the
history. The backend is for players only; verifiers need an API endpoint.
The claude process gets the parent environment without ANTHROPIC_API_KEY and
api_key_env, so it uses the Claude login.
"""

import atexit
import json
import os
import shutil
import subprocess
import tempfile
import uuid
from typing import Any, Dict, List

from .llm_player import LLMPlayer

BACKEND = "claude-code"


class ClaudeCodePlayer(LLMPlayer):

    def __init__(self, model_config: Dict[str, Any]):
        # Deliberately skips LLMPlayer.__init__: no API key or HTTP client.
        if shutil.which("claude") is None:
            raise ValueError("The claude CLI is not on PATH (needed for backend 'claude-code')")
        extra_args = model_config.get("extra_args", [])
        if not (isinstance(extra_args, list) and all(isinstance(a, str) for a in extra_args)):
            raise ValueError("extra_args must be a list of strings")
        timeout = model_config.get("timeout", 600)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds")
        self.model_config = model_config
        self.model_name = model_config["model_name"]
        self.raw_responses = []
        self.additional_chat_kwargs = {}
        self.messages: List[Dict[str, str]] = []
        self.completion_tokens = 0
        self.prompt_tokens = 0
        self.price = 0
        self.workdir = model_config.get("workdir")
        if not self.workdir:
            self.workdir = tempfile.mkdtemp(prefix="mtgbench-claude-code-")
            atexit.register(shutil.rmtree, self.workdir, ignore_errors=True)
        os.makedirs(self.workdir, exist_ok=True)
        self._session_id = None
        self._session_len = 0

    def initialize_player_with_prompts(self, system_prompt: str, initial_user_message: str):
        super().initialize_player_with_prompts(system_prompt, initial_user_message)
        self._session_id = None
        self._session_len = 0

    def reset(self):
        super().reset()
        self._session_id = None
        self._session_len = 0

    def _pending_user_text(self) -> str:
        """User messages after the last assistant turn, which the session has not seen."""
        tail = []
        for message in reversed(self.messages):
            if message["role"] == "assistant":
                break
            tail.append(message["content"])
        return "\n\n".join(reversed(tail))

    def _command(self) -> List[str]:
        cfg = self.model_config
        cmd = [
            "claude", "-p",
            "--model", self.model_name,
            "--output-format", "json",
            "--tools", "",
            "--strict-mcp-config",
            "--safe-mode",
        ]
        if cfg.get("effort"):
            cmd += ["--effort", str(cfg["effort"])]
        cmd += list(cfg.get("extra_args", []))
        return cmd

    def _get_move_once(self) -> str:
        # A shorter history than last time means a new episode.
        if len(self.messages) < self._session_len:
            self._session_id = None

        cmd = self._command()
        if self._session_id is None:
            session_id = str(uuid.uuid4())
            cmd += ["--session-id", session_id]
        else:
            session_id = self._session_id
            cmd += ["--resume", session_id]

        # An API key in the environment would take precedence over the Claude login.
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "api_key_env")}
        proc = subprocess.run(
            cmd,
            input=self._pending_user_text(),
            capture_output=True,
            text=True,
            cwd=self.workdir,
            env=env,
            timeout=self.model_config.get("timeout", 600),
        )
        try:
            out = json.loads(proc.stdout)
        except json.JSONDecodeError:
            out = None
        if not isinstance(out, dict):
            raise ValueError(
                f"claude -p exited with {proc.returncode}: {proc.stderr[-500:] or proc.stdout[-500:]}"
            )
        if out.get("is_error") or proc.returncode != 0:
            raise ValueError(f"claude -p error (exit {proc.returncode}): {str(out.get('result'))[:500]}")

        usage = out.get("usage") or {}
        self.prompt_tokens += (
            (usage.get("input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0)
        )
        self.completion_tokens += usage.get("output_tokens") or 0
        self.price += out.get("total_cost_usd") or 0
        self.raw_responses.append(
            {k: out.get(k) for k in ("session_id", "usage", "total_cost_usd", "duration_ms", "num_turns")}
        )

        text = out.get("result")
        if self._is_empty_response(text):
            # Session state stays as before this call, so the retry resends this
            # turn in the same session (or starts the episode again on turn 1).
            raise ValueError("claude -p returned an empty result")
        self._session_id = out.get("session_id") or session_id
        self._session_len = len(self.messages)
        return str(text).strip()


def create_player(model_config: Dict[str, Any]) -> LLMPlayer:
    """Player for a models.json entry: Claude Code or an OpenAI-compatible endpoint."""
    backend = model_config.get("backend")
    if backend == BACKEND:
        return ClaudeCodePlayer(model_config)
    if backend is not None:
        raise ValueError(f"Unknown backend {backend!r}; use {BACKEND!r} or leave it out")
    return LLMPlayer(model_config)
