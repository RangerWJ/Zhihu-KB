import type {
  ArticleDetail,
  ArticleListResponse,
  ChatMessageItem,
  ChatSessionDetail,
  ChatSessionSummary,
  FilterState,
  OverviewResponse,
} from "../types/api";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const body = await resp.json();
      if (body?.detail) msg = String(body.detail);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return (await resp.json()) as T;
}

export function fetchOverview(): Promise<OverviewResponse> {
  return requestJson<OverviewResponse>("/api/overview");
}

export function fetchArticles(filters: FilterState, pageSize = 24): Promise<ArticleListResponse> {
  const params = new URLSearchParams();
  if (filters.q.trim()) params.set("q", filters.q.trim());
  if (filters.collection_id) params.set("collection_id", filters.collection_id);
  if (filters.domain_id) params.set("domain_id", filters.domain_id);
  if (filters.subdomain_id) params.set("subdomain_id", filters.subdomain_id);
  if (filters.tag) params.set("tag", filters.tag);
  if (filters.content_type) params.set("content_type", filters.content_type);
  if (filters.depth) params.set("depth", filters.depth);
  if (filters.article_type) params.set("article_type", filters.article_type);
  if (filters.starred) params.set("starred", "true");
  params.set("sort", filters.sort);
  params.set("page", String(filters.page));
  params.set("page_size", String(pageSize));
  return requestJson<ArticleListResponse>(`/api/articles?${params.toString()}`);
}

export function fetchArticleDetail(uid: string): Promise<ArticleDetail> {
  return requestJson<ArticleDetail>(`/api/articles/${encodeURIComponent(uid)}`);
}

export function toggleStar(uid: string, starred: boolean): Promise<{ starred: boolean }> {
  return requestJson(`/api/articles/${encodeURIComponent(uid)}/star`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ starred }),
  });
}

export function recordOpen(uid: string, scroll_progress?: number): Promise<void> {
  return requestJson(`/api/articles/${encodeURIComponent(uid)}/open`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(scroll_progress !== undefined ? { scroll_progress } : {}),
  });
}

export function rebuildSearchIndex(): Promise<{ indexed_articles: number }> {
  return requestJson("/api/index/rebuild", { method: "POST" });
}

export function updateDeepSeekSettings(payload: {
  api_key?: string;
  base_url?: string;
  model?: string;
  reasoner_model?: string;
}): Promise<{
  configured: boolean;
  masked_key: string;
  base_url: string;
  model: string;
  reasoner_model: string;
}> {
  return requestJson("/api/settings/deepseek", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// ------------------------------------------------------------------
// Single-article isolated chat sessions API
// ------------------------------------------------------------------

export async function listSessions(articleUid: string): Promise<ChatSessionSummary[]> {
  const res = await requestJson<{ sessions: ChatSessionSummary[] }>(
    `/api/articles/${encodeURIComponent(articleUid)}/sessions`
  );
  return res.sessions;
}

export function createSession(
  articleUid: string,
  opts?: { title?: string; model?: string }
): Promise<ChatSessionDetail> {
  return requestJson<ChatSessionDetail>(
    `/api/articles/${encodeURIComponent(articleUid)}/sessions`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: opts?.title || "新对话", model: opts?.model }),
    }
  );
}

export function getSession(articleUid: string, sessionId: string): Promise<ChatSessionDetail> {
  return requestJson<ChatSessionDetail>(
    `/api/articles/${encodeURIComponent(articleUid)}/sessions/${encodeURIComponent(sessionId)}`
  );
}

export function renameSession(
  articleUid: string,
  sessionId: string,
  title: string
): Promise<ChatSessionDetail> {
  return requestJson<ChatSessionDetail>(
    `/api/articles/${encodeURIComponent(articleUid)}/sessions/${encodeURIComponent(sessionId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }
  );
}

export function deleteSession(articleUid: string, sessionId: string): Promise<{ deleted: boolean }> {
  return requestJson(
    `/api/articles/${encodeURIComponent(articleUid)}/sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" }
  );
}

export interface StreamTurnCallbacks {
  onDelta: (text: string) => void;
  onReasoning: (text: string) => void;
  onDone: (payload: {
    session_id: string;
    session_title: string;
    user_message: ChatMessageItem;
    assistant_message: ChatMessageItem;
    prompt_tokens: number;
    completion_tokens: number;
  }) => void;
  onError: (message: string) => void;
}

export async function streamChatTurn(
  articleUid: string,
  sessionId: string,
  payload: { message: string; quote?: string; model?: string },
  callbacks: StreamTurnCallbacks,
  signal?: AbortSignal
): Promise<void> {
  const resp = await fetch(
    `/api/articles/${encodeURIComponent(articleUid)}/sessions/${encodeURIComponent(sessionId)}/chat`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(payload),
      signal,
    }
  );

  if (!resp.ok || !resp.body) {
    let errText = `请求失败 (HTTP ${resp.status})`;
    try {
      const json = await resp.json();
      if (json?.detail) errText = String(json.detail);
    } catch {
      // ignore
    }
    callbacks.onError(errText);
    return;
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processEventBlock = (block: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split("\n")) {
      const line = rawLine.trimEnd();
      if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
    if (!dataLines.length) return;
    const rawData = dataLines.join("\n");
    try {
      const parsed = JSON.parse(rawData);
      if (eventName === "delta" && parsed.delta) {
        callbacks.onDelta(String(parsed.delta));
      } else if (eventName === "reasoning" && parsed.delta) {
        callbacks.onReasoning(String(parsed.delta));
      } else if (eventName === "done") {
        callbacks.onDone(parsed);
      } else if (eventName === "error") {
        callbacks.onError(String(parsed.message || "未知对话错误"));
      }
    } catch {
      // ignore malformed frame
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let splitIdx = buffer.indexOf("\n\n");
    while (splitIdx !== -1) {
      const block = buffer.slice(0, splitIdx);
      buffer = buffer.slice(splitIdx + 2);
      if (block.trim()) processEventBlock(block);
      splitIdx = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) {
    processEventBlock(buffer);
  }
}
