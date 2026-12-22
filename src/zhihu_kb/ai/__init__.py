"""DeepSeek API client (JSON completions + SSE streaming + reasoning support)."""

from zhihu_kb.ai.deepseek_client import (
    CompletionResult,
    DeepSeekApiError,
    DeepSeekClient,
    DeepSeekConfigError,
    StreamChunk,
)

__all__ = [
    "CompletionResult",
    "DeepSeekApiError",
    "DeepSeekClient",
    "DeepSeekConfigError",
    "StreamChunk",
]
