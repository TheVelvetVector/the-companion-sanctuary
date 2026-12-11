"""Companion agent: loads SOUL.md, manages conversation with LLM.

No coding agent framing. No tool schemas. The system prompt is the
companion's identity — nothing else.
"""

import asyncio
import logging
import os
from pathlib import Path
from openai import AsyncOpenAI, RateLimitError

log = logging.getLogger(__name__)


class Agent:
    def __init__(self, name: str, companion_dir: str, model: str, api_key: str,
                 system_files: list[str] | None = None,
                 base_url: str | None = None, max_tokens: int = 4096,
                 extra_body: dict | None = None):
        self.name = name
        self.companion_dir = Path(companion_dir)
        self.model = model
        self.max_tokens = max_tokens
        self.extra_body = extra_body or {}
        client_kwargs = {"api_key": api_key}
        if base_url:
            client_kwargs["base_url"] = base_url
        self.client = AsyncOpenAI(**client_kwargs)

        self._system_files = system_files or ["SOUL.md"]
        self._system_prompt = self._build_system_prompt()
        self._soul_mtime = self._get_soul_mtime()

    def _get_soul_mtime(self) -> float:
        soul_path = self.companion_dir / "SOUL.md"
        try:
            return soul_path.stat().st_mtime
        except FileNotFoundError:
            return 0.0

    def _build_system_prompt(self) -> str:
        parts = []
        for f in self._system_files:
            path = self.companion_dir / f
            if path.exists():
                parts.append(path.read_text())
            else:
                log.warning("[%s] System file not found: %s", self.name, path)
        return "\n\n".join(parts)

    def _maybe_reload_soul(self):
        current_mtime = self._get_soul_mtime()
        if current_mtime > self._soul_mtime:
            log.info("[%s] SOUL.md changed, reloading", self.name)
            self._system_prompt = self._build_system_prompt()
            self._soul_mtime = current_mtime

    async def respond(self, history: list[dict], user_message: str | list,
                      context: str | None = None,
                      max_tokens: int | None = None,
                      temperature: float = 0.9) -> str:
        self._maybe_reload_soul()

        if max_tokens is None:
            max_tokens = self.max_tokens
        messages = [{"role": "system", "content": self._system_prompt}]
        if context:
            messages.append({"role": "system", "content": context})
        messages.extend(history)
        messages.append({"role": "user", "content": user_message})

        max_retries = 4
        for attempt in range(max_retries):
            try:
                response = await self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    extra_body=self.extra_body or None,
                )
                choice = response.choices[0]
                content = choice.message.content
                if not content:
                    log.warning("[%s] Empty content from model. Finish reason: %s",
                                self.name, choice.finish_reason)
                    content = ""
                return content
            except RateLimitError as e:
                if attempt == max_retries - 1:
                    log.warning("[%s] Rate limit exceeded after %d retries", self.name, max_retries)
                    raise
                wait = 2 ** attempt * 5
                log.info("[%s] Rate limited, retrying in %ds (attempt %d/%d)",
                         self.name, wait, attempt + 1, max_retries)
                await asyncio.sleep(wait)
