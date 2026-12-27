"""Standalone OpenAI-compatible VLM client for Bind-then-Probe verification.

Environment variables:
  OPENAI_API_KEY          API key for OpenAI-compatible endpoint (required for Blind Binding / Form Audits)
  OPENAI_BASE_URL         Optional custom base URL (default: https://api.openai.com/v1)
  BLENDERWORKS_VLM_MODEL  Optional model override (default: gpt-5.1 / caller-supplied judge)
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import urllib.request
from pathlib import Path


def _encode_image_data_url(image_path: str) -> str:
    p = Path(image_path)
    mime, _ = mimetypes.guess_type(str(p))
    if not mime:
        mime = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def call_vlm(
    judge: str,
    system: str,
    messages: list[dict],
    out_prefix: Path | None = None,
    max_tokens: int = 8000,
) -> str:
    """Call an OpenAI-compatible chat completions API with text and image blocks."""
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY is not set. Set OPENAI_API_KEY (and optionally OPENAI_BASE_URL "
            "and BLENDERWORKS_VLM_MODEL) to run Blind Semantic Binding or Dual-Ortho Form Audits."
        )

    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("BLENDERWORKS_VLM_MODEL", judge)

    api_messages: list[dict] = [{"role": "system", "content": system}]
    for msg in messages:
        parts = []
        for item in msg.get("content", []):
            if "text" in item:
                parts.append({"type": "text", "text": item["text"]})
            elif "image" in item:
                parts.append({
                    "type": "image_url",
                    "image_url": {"url": _encode_image_data_url(item["image"])},
                })
        api_messages.append({"role": msg.get("role", "user"), "content": parts})

    body = {
        "model": model,
        "messages": api_messages,
        "max_completion_tokens": max_tokens,
    }
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    reply = raw["choices"][0]["message"]["content"]
    if out_prefix is not None:
        out_prefix = Path(out_prefix)
        out_prefix.parent.mkdir(parents=True, exist_ok=True)
        out_prefix.with_suffix(".reply.txt").write_text(reply, encoding="utf-8")
    return reply
