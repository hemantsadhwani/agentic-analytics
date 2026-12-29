"""The three prompts of the vision model, their versions and their token limits.

A version is part of the cache key: change a prompt, change its version, and pictures are read again.
"""

from __future__ import annotations

from agentic_reporting.core import prompts

CAPTION_PROMPT_VERSION = "caption-1"
READ_PROMPT_VERSION = "read-1"
CAPTION_MAX_TOKENS = 400
READ_MAX_TOKENS = 4000

SYSTEM = prompts.load("sales_chat", "describe_system").text

CAPTION_PROMPT = prompts.load("sales_chat", "describe_caption").text

READ_PROMPT = prompts.load("sales_chat", "describe_read").text
