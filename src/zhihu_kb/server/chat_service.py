"""Strictly single-article isolated streaming AI companion service (DeepSeek)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

from zhihu_kb.ai.deepseek_client import DeepSeekClient, DeepSeekConfigError, DeepSeekError
from zhihu_kb.config import Settings
from zhihu_kb.models.article import ArticleRecord
from zhihu_kb.models.chat import ChatMessage, ChatSession
from zhihu_kb.storage.conversation_store import ConversationStore


def build_article_system_prompt(article: ArticleRecord, *, max_article_chars: int = 48_000) -> str:
    """Construct a strict single-article system prompt binding AI context to ONE article."""
    body = (article.content_markdown or article.excerpt or "").strip()
    trimmed_note = ""
    if len(body) > max_article_chars:
        head_len = int(max_article_chars * 0.75)
        tail_len = max_article_chars - head_len
        body = (
            body[:head_len].rstrip()
            + "\n\n[... 原文过长，此处已按上下文窗口上限省略中段 ...]\n\n"
            + body[-tail_len:].lstrip()
        )
        trimmed_note = (
            f"\n注意：本篇原文总长约 {len(article.content_markdown)} 字，已保留前部与尾部共约 {max_article_chars} 字。"
            "若用户问到省略段落，请坦诚说明并请用户划词引用该段落。"
        )

    return (
        "你是用户的个人阅读伴读助手，正在陪同用户精读以下这一篇知乎收藏文章。\n"
        "严格遵循以下原则：\n"
        "1. 【单篇话题独立】本对话严格限定于当前这一篇文章及其引申讨论，不要混入或假设其他未提供文章的内容。\n"
        "2. 【忠实原文与清晰界定】优先基于原文内容回答问题；当你进行背景知识补充、反方批判性思考或方法论拓展时，请明确区分“原文观点”与“补充/延伸分析”。\n"
        "3. 【结构清晰、精炼高效】使用清晰的分点或 Markdown 排版，必要时可直接引用原文关键表述。\n"
        f"{trimmed_note}\n\n"
        f"===== 当前文章元信息 =====\n"
        f"文章 UID：{article.uid}\n"
        f"标题：{article.title}\n"
        f"作者：{article.author.name}\n"
        f"类型：{article.article_type.value}\n"
        f"赞同数：{article.voteup_count}\n"
        f"原文链接：{article.source_url}\n\n"
        f"===== 当前文章完整正文 =====\n"
        f"{body}\n"
    )


def _format_sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class ArticleChatService:
    """Streams single-article DeepSeek responses and persists every completed turn locally."""

    def __init__(
        self,
        settings: Settings,
        conversation_store: ConversationStore,
        ai_client: DeepSeekClient | None = None,
    ) -> None:
        self.settings = settings
        self.conversation_store = conversation_store
        self._override_client = ai_client

    def _client(self) -> DeepSeekClient:
        if self._override_client is not None:
            return self._override_client
        return DeepSeekClient(
            api_key=self.settings.deepseek_api_key,
            base_url=self.settings.deepseek_base_url,
            default_model=self.settings.deepseek_model,
        )

    def _build_messages(
        self,
        article: ArticleRecord,
        session: ChatSession,
        user_content: str,
        quote: str = "",
    ) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": build_article_system_prompt(
                    article,
                    max_article_chars=self.settings.chat_max_article_chars,
                ),
            }
        ]
        # Keep up to the most recent 24 messages (12 turns) to maintain smooth context bounds
        for hist in session.messages[-24:]:
            hist_text = hist.content
            if hist.role == "user" and hist.quote:
                hist_text = f"【引用原文片段】\n> {hist.quote}\n\n【我的问题】\n{hist.content}"
            messages.append({"role": hist.role, "content": hist_text})

        final_user_text = user_content.strip()
        if quote.strip():
            final_user_text = f"【引用原文片段】\n> {quote.strip()}\n\n【我的问题】\n{final_user_text}"
        messages.append({"role": "user", "content": final_user_text})
        return messages

    async def stream_turn_sse(
        self,
        *,
        article: ArticleRecord,
        session: ChatSession,
        user_content: str,
        quote: str = "",
        model: str | None = None,
    ) -> AsyncIterator[str]:
        """Yield SSE frames (`meta`, `reasoning`, `delta`, `done` or `error`) and persist locally."""
        if session.article_uid != article.uid:
            yield _format_sse(
                "error",
                {"message": "对话隔离校验失败：会话与当前文章不匹配，禁止跨文章对话。"},
            )
            return

        cleaned_msg = (user_content or "").strip()
        cleaned_quote = (quote or "").strip()
        if not cleaned_msg:
            yield _format_sse("error", {"message": "请输入要提问的内容。"})
            return

        target_model = (model or session.model or self.settings.deepseek_model).strip()
        client = self._client()
        payload_messages = self._build_messages(article, session, cleaned_msg, cleaned_quote)

        yield _format_sse(
            "meta",
            {
                "session_id": session.session_id,
                "article_uid": article.uid,
                "model": target_model,
            },
        )

        acc_content: list[str] = []
        acc_reasoning: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0

        try:
            async for chunk in client.stream_chat(payload_messages, model=target_model):
                if chunk.delta_reasoning:
                    acc_reasoning.append(chunk.delta_reasoning)
                    yield _format_sse("reasoning", {"delta": chunk.delta_reasoning})
                if chunk.delta_content:
                    acc_content.append(chunk.delta_content)
                    yield _format_sse("delta", {"delta": chunk.delta_content})
                if chunk.done:
                    prompt_tokens = chunk.prompt_tokens
                    completion_tokens = chunk.completion_tokens

            full_answer = "".join(acc_content).strip()
            full_reasoning = "".join(acc_reasoning).strip()

            user_msg = ChatMessage(
                role="user",
                content=cleaned_msg,
                quote=cleaned_quote,
                model=target_model,
            )
            assistant_msg = ChatMessage(
                role="assistant",
                content=full_answer,
                reasoning_content=full_reasoning,
                model=target_model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            updated_session = self.conversation_store.append_turn(
                article.uid,
                session.session_id,
                user_msg,
                assistant_msg,
                model=target_model,
            )

            yield _format_sse(
                "done",
                {
                    "session_id": updated_session.session_id,
                    "session_title": updated_session.title,
                    "user_message": user_msg.model_dump(mode="json"),
                    "assistant_message": assistant_msg.model_dump(mode="json"),
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                },
            )
        except (DeepSeekConfigError, DeepSeekError) as exc:
            yield _format_sse("error", {"message": str(exc)})
        except Exception as exc:  # noqa: BLE001
            yield _format_sse("error", {"message": f"对话生成异常：{exc}"})
