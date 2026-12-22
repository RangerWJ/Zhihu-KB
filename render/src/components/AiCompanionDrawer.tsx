import { useEffect, useRef, useState } from "react";
import { marked } from "marked";
import {
  Check,
  Edit3,
  Lock,
  Plus,
  Send,
  Settings,
  Sparkles,
  Square,
  Trash2,
  X,
} from "lucide-react";
import {
  createSession,
  deleteSession,
  getSession,
  listSessions,
  renameSession,
  streamChatTurn,
} from "../services/api";
import type {
  AiConfigStatus,
  ArticleDetail,
  ChatMessageItem,
  ChatSessionSummary,
} from "../types/api";

interface AiCompanionDrawerProps {
  article: ArticleDetail;
  aiStatus?: AiConfigStatus;
  pendingQuote: string;
  onClearQuote: () => void;
  onOpenSettings: () => void;
  onSessionsChanged: () => void;
  onClose: () => void;
}

const QUICK_PROMPTS = [
  { label: "核心论点提炼", prompt: "请提炼这篇文章的核心论点、关键论据和最终结论，用清晰的分点总结。" },
  { label: "通俗拆解难点", prompt: "这篇文章里有哪些概念或推理比较晦涩？请用通俗直观的类比帮我拆解。" },
  { label: "批判性反方视角", prompt: "请站在批判性思维的角度审视本文观点：它的前提假设、局限性或可能的反方观点是什么？" },
  { label: "延伸背景补充", prompt: "请结合本文核心话题，为我补充文中未展开但值得了解的背景知识或延伸阅读方向。" },
];

// Escape raw HTML in AI markdown replies to prevent injection while keeping clean Markdown formatting
const safeRenderer = new marked.Renderer();
safeRenderer.html = ({ text }: { text: string }) =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function renderChatMarkdown(text: string): string {
  return marked.parse(text || "", {
    renderer: safeRenderer,
    breaks: true,
    gfm: true,
  }) as string;
}

export function AiCompanionDrawer({
  article,
  aiStatus,
  pendingQuote,
  onClearQuote,
  onOpenSettings,
  onSessionsChanged,
  onClose,
}: AiCompanionDrawerProps) {
  const [width, setWidth] = useState(420);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>(article.sessions);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(
    article.sessions[0]?.session_id ?? null
  );
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [loadingSession, setLoadingSession] = useState(false);

  const [model, setModel] = useState<string>(aiStatus?.default_model || "deepseek-chat");
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [streamContent, setStreamContent] = useState("");
  const [streamReasoning, setStreamReasoning] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [renaming, setRenaming] = useState(false);
  const [renameText, setRenameText] = useState("");

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Strict single-article reset whenever `article.uid` changes!
  useEffect(() => {
    abortRef.current?.abort();
    setStreaming(false);
    setStreamContent("");
    setStreamReasoning("");
    setErrorMsg(null);
    setRenaming(false);
    setSessions(article.sessions);
    setActiveSessionId(article.sessions[0]?.session_id ?? null);
    setMessages([]);
  }, [article.uid]);

  // Load selected session messages for THIS article ONLY
  useEffect(() => {
    if (!activeSessionId) {
      setMessages([]);
      return;
    }
    let cancelled = false;
    setLoadingSession(true);
    getSession(article.uid, activeSessionId)
      .then((detail) => {
        if (!cancelled) {
          setMessages(detail.messages);
          if (detail.model) setModel(detail.model);
        }
      })
      .catch((err) => {
        if (!cancelled) setErrorMsg(String(err.message || err));
      })
      .finally(() => {
        if (!cancelled) setLoadingSession(false);
      });
    return () => {
      cancelled = true;
    };
  }, [article.uid, activeSessionId]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, streamContent, streamReasoning]);

  const handleStartResize = (e: React.MouseEvent) => {
    e.preventDefault();
    const startX = e.clientX;
    const startWidth = width;
    const onMove = (ev: MouseEvent) => {
      const next = Math.min(680, Math.max(320, startWidth + (startX - ev.clientX)));
      setWidth(next);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  };

  const refreshSessions = async (selectId?: string) => {
    const fresh = await listSessions(article.uid);
    setSessions(fresh);
    if (selectId) {
      setActiveSessionId(selectId);
    } else if (fresh.length > 0 && !fresh.some((s) => s.session_id === activeSessionId)) {
      setActiveSessionId(fresh[0].session_id);
    } else if (fresh.length === 0) {
      setActiveSessionId(null);
      setMessages([]);
    }
    onSessionsChanged();
  };

  const handleNewSession = async () => {
    if (streaming) return;
    setErrorMsg(null);
    const created = await createSession(article.uid, { title: "新对话", model });
    await refreshSessions(created.session_id);
    setMessages([]);
  };

  const handleDeleteSession = async () => {
    if (!activeSessionId || streaming) return;
    await deleteSession(article.uid, activeSessionId);
    await refreshSessions();
  };

  const handleConfirmRename = async () => {
    if (!activeSessionId || !renameText.trim()) {
      setRenaming(false);
      return;
    }
    await renameSession(article.uid, activeSessionId, renameText.trim());
    setRenaming(false);
    await refreshSessions(activeSessionId);
  };

  const handleSend = async (overrideText?: string) => {
    const promptText = (overrideText ?? input).trim();
    if (!promptText || streaming) return;

    setErrorMsg(null);
    let sid = activeSessionId;
    if (!sid) {
      const created = await createSession(article.uid, { title: "新对话", model });
      sid = created.session_id;
      setActiveSessionId(sid);
    }

    const quoteToSend = pendingQuote.trim();
    const optimisticUserMsg: ChatMessageItem = {
      id: `tmp_${Date.now()}`,
      role: "user",
      content: promptText,
      reasoning_content: "",
      quote: quoteToSend,
      model,
      prompt_tokens: 0,
      completion_tokens: 0,
      created_at: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, optimisticUserMsg]);
    if (!overrideText) setInput("");
    if (quoteToSend) onClearQuote();

    setStreaming(true);
    setStreamContent("");
    setStreamReasoning("");

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChatTurn(
        article.uid,
        sid,
        { message: promptText, quote: quoteToSend, model },
        {
          onDelta: (d) => setStreamContent((prev) => prev + d),
          onReasoning: (r) => setStreamReasoning((prev) => prev + r),
          onDone: (donePayload) => {
            setMessages((prev) => [
              ...prev.filter((m) => m.id !== optimisticUserMsg.id),
              donePayload.user_message,
              donePayload.assistant_message,
            ]);
            setStreamContent("");
            setStreamReasoning("");
            setStreaming(false);
            refreshSessions(donePayload.session_id);
          },
          onError: (msg) => {
            setErrorMsg(msg);
            setMessages((prev) => prev.filter((m) => m.id !== optimisticUserMsg.id));
            setStreaming(false);
            setStreamContent("");
            setStreamReasoning("");
          },
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setErrorMsg(String((err as Error).message || err));
      }
      setStreaming(false);
    }
  };

  const activeSession = sessions.find((s) => s.session_id === activeSessionId);

  return (
    <aside className="ai-drawer" style={{ width }} aria-label="AI 单篇伴读对话">
      <div className="ai-resize-handle" onMouseDown={handleStartResize} title="拖拽调整宽度" />

      {/* Header + Isolation Indicator + Multi-Session Controls */}
      <div className="ai-drawer-header">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 600, fontSize: 14 }}>
            <Sparkles size={16} style={{ color: "var(--md-primary)" }} />
            <span>DeepSeek 伴读</span>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 4 }}>
            <select
              className="m3-select"
              style={{ height: 28, fontSize: 12, padding: "0 8px" }}
              value={model}
              onChange={(e) => setModel(e.target.value)}
              disabled={streaming}
              title="切换 DeepSeek 模型"
            >
              <option value={aiStatus?.default_model || "deepseek-chat"}>deepseek-chat</option>
              <option value={aiStatus?.reasoner_model || "deepseek-reasoner"}>
                deepseek-reasoner (R1)
              </option>
            </select>
            <button className="icon-btn" style={{ width: 28, height: 28 }} onClick={onClose} title="收起伴读抽屉">
              <X size={16} />
            </button>
          </div>
        </div>

        <div className="ai-isolation-pill">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            <Lock size={12} /> 话题独立 · 仅绑定当前文章 · 对话本地保存
          </span>
          <span>{sessions.length} 组历史</span>
        </div>

        <div className="ai-session-bar">
          {renaming ? (
            <>
              <input
                className="m3-input"
                style={{ height: 30, fontSize: 12.5, flex: 1 }}
                value={renameText}
                onChange={(e) => setRenameText(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleConfirmRename()}
                autoFocus
              />
              <button className="icon-btn" style={{ width: 28, height: 28 }} onClick={handleConfirmRename}>
                <Check size={15} />
              </button>
              <button className="icon-btn" style={{ width: 28, height: 28 }} onClick={() => setRenaming(false)}>
                <X size={15} />
              </button>
            </>
          ) : (
            <>
              <select
                className="m3-select"
                style={{ height: 32, flex: 1, fontSize: 12.5, minWidth: 0 }}
                value={activeSessionId ?? ""}
                onChange={(e) => setActiveSessionId(e.target.value || null)}
                disabled={streaming || sessions.length === 0}
              >
                {sessions.length === 0 ? (
                  <option value="">当前文章暂无历史对话</option>
                ) : (
                  sessions.map((s) => (
                    <option key={s.session_id} value={s.session_id}>
                      {s.title} ({s.message_count / 2} 轮)
                    </option>
                  ))
                )}
              </select>

              <button
                className="m3-btn m3-btn-tonal"
                style={{ height: 32, padding: "0 10px", fontSize: 12 }}
                onClick={handleNewSession}
                disabled={streaming}
                title="为当前文章开启一组全新独立对话"
              >
                <Plus size={14} /> 新对话
              </button>

              {activeSession && (
                <>
                  <button
                    className="icon-btn"
                    style={{ width: 28, height: 28 }}
                    onClick={() => {
                      setRenameText(activeSession.title);
                      setRenaming(true);
                    }}
                    disabled={streaming}
                    title="重命名对话"
                  >
                    <Edit3 size={14} />
                  </button>
                  <button
                    className="icon-btn"
                    style={{ width: 28, height: 28 }}
                    onClick={handleDeleteSession}
                    disabled={streaming}
                    title="删除此组对话"
                  >
                    <Trash2 size={14} />
                  </button>
                </>
              )}
            </>
          )}
        </div>
      </div>

      {/* Chat Messages Area */}
      <div className="ai-messages">
        {!aiStatus?.configured && (
          <div
            style={{
              padding: "12px 14px",
              borderRadius: 12,
              background: "var(--md-accent-amber-bg)",
              color: "var(--md-accent-amber)",
              fontSize: 12.5,
              lineHeight: 1.55,
            }}
          >
            <div>尚未配置本地 DeepSeek API Key，配置后即可针对本文发起流式问答并自动归档。</div>
            <button
              className="m3-btn"
              style={{ marginTop: 8, height: 30, fontSize: 12 }}
              onClick={onOpenSettings}
            >
              <Settings size={13} /> 立即配置 API Key
            </button>
          </div>
        )}

        {loadingSession ? (
          <div style={{ textAlign: "center", padding: 24, color: "var(--md-ink-muted)", fontSize: 13 }}>
            正在加载对话历史...
          </div>
        ) : messages.length === 0 && !streaming ? (
          <div style={{ padding: "18px 6px", color: "var(--md-ink-secondary)", fontSize: 13, lineHeight: 1.6 }}>
            <div style={{ fontWeight: 600, color: "var(--md-ink)", marginBottom: 6 }}>
              围绕《{article.title.slice(0, 32)}{article.title.length > 32 ? "…" : ""}》提问
            </div>
            <div>
              你可以直接点选下方快捷问题，或在左侧正文中<strong>划选任意段落 → 点击“划词问 AI”</strong>。
              本对话严格限定于当前文章，支持多轮追问与多组话题并行保存。
            </div>
          </div>
        ) : (
          messages.map((msg) => (
            <div key={msg.id} className={`chat-bubble ${msg.role}`}>
              {msg.role === "user" && msg.quote && (
                <div className="chat-quote-box">引用原文：{msg.quote}</div>
              )}
              {msg.role === "assistant" && msg.reasoning_content && (
                <details className="chat-reasoning">
                  <summary>深度思考过程</summary>
                  <div style={{ whiteSpace: "pre-wrap", marginTop: 6 }}>{msg.reasoning_content}</div>
                </details>
              )}
              {msg.role === "assistant" ? (
                <div
                  className="chat-markdown"
                  dangerouslySetInnerHTML={{ __html: renderChatMarkdown(msg.content) }}
                />
              ) : (
                <div style={{ whiteSpace: "pre-wrap" }}>{msg.content}</div>
              )}
              {msg.role === "assistant" && (msg.prompt_tokens > 0 || msg.completion_tokens > 0) && (
                <div style={{ marginTop: 8, fontSize: 11, color: "var(--md-ink-muted)" }}>
                  {msg.model} · Tokens: {msg.prompt_tokens} / {msg.completion_tokens}
                </div>
              )}
            </div>
          ))
        )}

        {streaming && (
          <div className="chat-bubble assistant">
            {streamReasoning && (
              <details className="chat-reasoning" open>
                <summary>正在思考...</summary>
                <div style={{ whiteSpace: "pre-wrap", marginTop: 6 }}>{streamReasoning}</div>
              </details>
            )}
            <div
              className="chat-markdown"
              dangerouslySetInnerHTML={{
                __html: renderChatMarkdown(streamContent || "思考中..."),
              }}
            />
          </div>
        )}

        {errorMsg && (
          <div
            style={{
              padding: "10px 12px",
              borderRadius: 10,
              background: "#fce8e6",
              color: "#a50e0e",
              fontSize: 12.5,
            }}
          >
            {errorMsg}
          </div>
        )}

        <div ref={messagesEndRef} />
      </div>

      {/* Composer */}
      <div className="ai-composer">
        {messages.length === 0 && !streaming && (
          <div className="quick-prompts">
            {QUICK_PROMPTS.map((qp) => (
              <button
                key={qp.label}
                className="chip"
                onClick={() => handleSend(qp.prompt)}
              >
                {qp.label}
              </button>
            ))}
          </div>
        )}

        {pendingQuote && (
          <div
            className="chat-quote-box"
            style={{
              margin: 0,
              display: "flex",
              alignItems: "flex-start",
              justifyContent: "space-between",
              gap: 8,
            }}
          >
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", maxHeight: 54 }}>
              已引用片段：{pendingQuote}
            </span>
            <button
              className="icon-btn"
              style={{ width: 22, height: 22, flexShrink: 0 }}
              onClick={onClearQuote}
              title="移除引用"
            >
              <X size={13} />
            </button>
          </div>
        )}

        <div className="composer-box">
          <textarea
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleSend();
              }
            }}
            placeholder="就本文提问、追问或要求补充背景... (Enter 发送，Shift+Enter 换行)"
            disabled={streaming}
          />
          {streaming ? (
            <button
              className="icon-btn active"
              onClick={() => abortRef.current?.abort()}
              title="停止生成"
            >
              <Square size={15} />
            </button>
          ) : (
            <button
              className="icon-btn active"
              onClick={() => handleSend()}
              disabled={!input.trim()}
              title="发送"
            >
              <Send size={16} />
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}
