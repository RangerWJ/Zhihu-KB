import { useEffect, useMemo, useRef, useState } from "react";
import hljs from "highlight.js";
import katex from "katex";
import {
  ArrowLeft,
  Bookmark,
  ExternalLink,
  List,
  MessageSquareText,
  Sparkles,
  ThumbsUp,
  Type,
  AlertTriangle,
} from "lucide-react";
import type { ArticleDetail, ReaderPreferences } from "../types/api";

interface TocItem {
  id: string;
  text: string;
  level: number;
}

interface ArticleReaderProps {
  article: ArticleDetail;
  prefs: ReaderPreferences;
  onUpdatePrefs: (patch: Partial<ReaderPreferences>) => void;
  onBack: () => void;
  onToggleStar: () => void;
  onToggleAiDrawer: () => void;
  aiDrawerOpen: boolean;
  onAskAiWithQuote: (quote: string) => void;
  onFilterByTag: (tag: string) => void;
  onProgressChange?: (progress: number) => void;
}

export function ArticleReader({
  article,
  prefs,
  onUpdatePrefs,
  onBack,
  onToggleStar,
  onToggleAiDrawer,
  aiDrawerOpen,
  onAskAiWithQuote,
  onFilterByTag,
  onProgressChange,
}: ArticleReaderProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const proseRef = useRef<HTMLDivElement>(null);

  const [progress, setProgress] = useState(0);
  const [toc, setToc] = useState<TocItem[]>([]);
  const [tocOpen, setTocOpen] = useState(false);
  const [typoOpen, setTypoOpen] = useState(false);
  const [lightboxSrc, setLightboxSrc] = useState<string | null>(null);
  const [selectionPopup, setSelectionPopup] = useState<{
    text: string;
    x: number;
    y: number;
  } | null>(null);

  // Reset scroll when switching article
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = 0;
    }
    setProgress(0);
    setSelectionPopup(null);
  }, [article.uid]);

  // Enhance rendered original HTML: KaTeX math, Highlight.js code + copy button, TOC headings, lightbox clicks
  useEffect(() => {
    const root = proseRef.current;
    if (!root) return;

    // 1) Render KaTeX for Zhihu offline math spans
    const mathNodes = root.querySelectorAll<HTMLElement>("span.ztext-math");
    mathNodes.forEach((node) => {
      const rawTex = node.getAttribute("data-tex") || node.textContent || "";
      if (!rawTex.trim()) return;
      const isDisplay =
        rawTex.endsWith("\\\\") || rawTex.includes("\n") || rawTex.includes("\\begin{");
      const cleanTex = rawTex.endsWith("\\\\") ? rawTex.slice(0, -2).trim() : rawTex.trim();
      try {
        katex.render(cleanTex, node, {
          displayMode: isDisplay,
          throwOnError: false,
          strict: false,
        });
      } catch {
        // leave raw tex visible if malformed
      }
    });

    // 2) Syntax highlight code blocks & attach copy button
    const preNodes = root.querySelectorAll<HTMLPreElement>("pre");
    preNodes.forEach((pre) => {
      const code = pre.querySelector("code");
      if (code && !code.classList.contains("hljs")) {
        try {
          hljs.highlightElement(code as HTMLElement);
        } catch {
          // ignore
        }
      }
      if (!pre.querySelector(".code-copy-btn")) {
        const btn = document.createElement("button");
        btn.className = "code-copy-btn";
        btn.type = "button";
        btn.textContent = "复制";
        btn.onclick = () => {
          const text = code ? code.textContent || "" : pre.textContent || "";
          navigator.clipboard?.writeText(text).then(() => {
            btn.textContent = "已复制";
            setTimeout(() => {
              btn.textContent = "复制";
            }, 1400);
          });
        };
        pre.appendChild(btn);
      }
    });

    // 3) Extract Table of Contents from headings
    const headings = root.querySelectorAll<HTMLElement>("h1, h2, h3, h4");
    const extracted: TocItem[] = [];
    headings.forEach((h, idx) => {
      const text = (h.textContent || "").trim();
      if (!text) return;
      const id = `sec-${idx}`;
      h.id = id;
      extracted.push({ id, text, level: Number(h.tagName.slice(1)) });
    });
    setToc(extracted);

    // 4) Image click-to-zoom lightbox
    const handleClick = (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && target.tagName === "IMG") {
        const src = (target as HTMLImageElement).src;
        if (src) setLightboxSrc(src);
      }
    };
    root.addEventListener("click", handleClick);
    return () => root.removeEventListener("click", handleClick);
  }, [article.uid, article.reader_html]);

  // Text-selection "问 AI" floating popover
  useEffect(() => {
    const handleMouseUp = () => {
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || !proseRef.current) {
        setSelectionPopup(null);
        return;
      }
      const text = sel.toString().trim();
      if (text.length < 4) {
        setSelectionPopup(null);
        return;
      }
      if (
        !proseRef.current.contains(sel.anchorNode) ||
        !proseRef.current.contains(sel.focusNode)
      ) {
        setSelectionPopup(null);
        return;
      }
      const rect = sel.getRangeAt(0).getBoundingClientRect();
      setSelectionPopup({
        text: text.slice(0, 600),
        x: rect.left + rect.width / 2,
        y: Math.max(76, rect.top - 8),
      });
    };
    document.addEventListener("mouseup", handleMouseUp);
    return () => document.removeEventListener("mouseup", handleMouseUp);
  }, []);

  // Close lightbox on Escape
  useEffect(() => {
    if (!lightboxSrc) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setLightboxSrc(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lightboxSrc]);

  const handleScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    const maxScroll = el.scrollHeight - el.clientHeight;
    const pct = maxScroll > 0 ? Math.min(1, Math.max(0, el.scrollTop / maxScroll)) : 1;
    setProgress(pct);
    onProgressChange?.(pct);
  };

  const readingMinutes = useMemo(
    () => Math.max(1, Math.round((article.word_count || 400) / 450)),
    [article.word_count]
  );

  const formattedDate = article.created_time
    ? new Date(article.created_time).toLocaleDateString("zh-CN")
    : "";

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      {/* Reader Action Toolbar */}
      <div className="reader-toolbar">
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          <button className="m3-btn" onClick={onBack}>
            <ArrowLeft size={15} /> 返回列表
          </button>
          {toc.length > 0 && (
            <button
              className={`icon-btn ${tocOpen ? "active" : ""}`}
              onClick={() => setTocOpen((v) => !v)}
              title="文章目录大纲"
            >
              <List size={18} />
            </button>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button
            className={`icon-btn ${article.reading_meta.starred ? "active" : ""}`}
            onClick={onToggleStar}
            title={article.reading_meta.starred ? "取消标星" : "标星收藏"}
          >
            <Bookmark
              size={18}
              fill={article.reading_meta.starred ? "currentColor" : "none"}
            />
          </button>

          <button
            className={`icon-btn ${typoOpen ? "active" : ""}`}
            onClick={() => setTypoOpen((v) => !v)}
            title="阅读排版设置（字号/行距/页宽/字体）"
          >
            <Type size={18} />
          </button>

          {article.source_url && (
            <a
              className="icon-btn"
              href={article.source_url}
              target="_blank"
              rel="noopener noreferrer"
              title="打开知乎原文"
            >
              <ExternalLink size={17} />
            </a>
          )}

          <button
            className={`m3-btn ${aiDrawerOpen ? "m3-btn-tonal" : "m3-btn-primary"}`}
            onClick={onToggleAiDrawer}
          >
            <MessageSquareText size={15} />
            <span>AI 伴读{article.sessions.length > 0 ? ` (${article.sessions.length})` : ""}</span>
          </button>
        </div>

        {typoOpen && (
          <div className="typo-popover" onClick={(e) => e.stopPropagation()}>
            <div style={{ fontWeight: 600, fontSize: 13.5 }}>阅读排版</div>
            <div className="typo-row">
              <span>字号 ({prefs.fontSize}px)</span>
              <div style={{ display: "flex", gap: 6 }}>
                <button
                  className="m3-btn"
                  style={{ height: 28, padding: "0 10px" }}
                  onClick={() =>
                    onUpdatePrefs({ fontSize: Math.max(14, prefs.fontSize - 1) })
                  }
                >
                  A-
                </button>
                <button
                  className="m3-btn"
                  style={{ height: 28, padding: "0 10px" }}
                  onClick={() =>
                    onUpdatePrefs({ fontSize: Math.min(24, prefs.fontSize + 1) })
                  }
                >
                  A+
                </button>
              </div>
            </div>

            <div className="typo-row">
              <span>行高 ({prefs.lineHeight.toFixed(1)})</span>
              <input
                type="range"
                min="1.5"
                max="2.2"
                step="0.1"
                value={prefs.lineHeight}
                onChange={(e) => onUpdatePrefs({ lineHeight: Number(e.target.value) })}
              />
            </div>

            <div className="typo-row">
              <span>版心宽度 ({prefs.maxWidth}px)</span>
              <input
                type="range"
                min="620"
                max="960"
                step="20"
                value={prefs.maxWidth}
                onChange={(e) => onUpdatePrefs({ maxWidth: Number(e.target.value) })}
              />
            </div>

            <div className="typo-row">
              <span>字体</span>
              <div style={{ display: "flex", gap: 6 }}>
                <button
                  className={`chip ${prefs.fontFamily === "sans" ? "active" : ""}`}
                  onClick={() => onUpdatePrefs({ fontFamily: "sans" })}
                >
                  无衬线
                </button>
                <button
                  className={`chip ${prefs.fontFamily === "serif" ? "active" : ""}`}
                  onClick={() => onUpdatePrefs({ fontFamily: "serif" })}
                >
                  衬线体
                </button>
              </div>
            </div>

            <div className="typo-row">
              <span>主题</span>
              <div style={{ display: "flex", gap: 6 }}>
                {(["light", "paper", "dark"] as const).map((t) => (
                  <button
                    key={t}
                    className={`chip ${prefs.theme === t ? "active" : ""}`}
                    onClick={() => onUpdatePrefs({ theme: t })}
                  >
                    {t === "light" ? "亮白" : t === "paper" ? "暖纸" : "深色"}
                  </button>
                ))}
              </div>
            </div>
          </div>
        )}

        <div className="reading-progress-track">
          <div className="reading-progress-fill" style={{ width: `${progress * 100}%` }} />
        </div>
      </div>

      {/* Reader Content Body + Optional TOC */}
      <div className="reader-layout" onClick={() => typoOpen && setTypoOpen(false)}>
        {tocOpen && toc.length > 0 && (
          <nav className="toc-panel" aria-label="文章目录">
            <div className="toc-title">文章目录</div>
            {toc.map((item) => (
              <button
                key={item.id}
                className="toc-link"
                style={{ paddingLeft: 8 + (item.level - 1) * 12 }}
                onClick={() => {
                  const target = proseRef.current?.querySelector(`#${item.id}`);
                  target?.scrollIntoView({ behavior: "smooth", block: "start" });
                }}
              >
                {item.text}
              </button>
            ))}
          </nav>
        )}

        <div className="reader-scroll" ref={scrollRef} onScroll={handleScroll}>
          <div className="reader-article-wrap" style={{ maxWidth: prefs.maxWidth }}>
            <header className="reader-header">
              <h1>{article.title}</h1>
              <div className="reader-meta-row">
                <strong>{article.author.name || "匿名用户"}</strong>
                {article.author.headline && (
                  <span style={{ opacity: 0.85 }}>{article.author.headline}</span>
                )}
                {article.column_title && <span>专栏：{article.column_title}</span>}
                <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                  <ThumbsUp size={13} /> {article.voteup_count.toLocaleString()}
                </span>
                {formattedDate && <span>发布于 {formattedDate}</span>}
                <span>约 {readingMinutes} 分钟 · {article.word_count.toLocaleString()} 字</span>
              </div>

              {article.collections.length > 0 && (
                <div className="reader-meta-row" style={{ marginTop: 8 }}>
                  <span>原知乎收藏夹：</span>
                  {article.collections.map((c) => (
                    <span key={c.collection_id} className="chip" style={{ cursor: "default" }}>
                      {c.title}
                    </span>
                  ))}
                </div>
              )}

              {/* AI 3-Layer Taxonomy Summary Card (when classified) */}
              {article.classification && (
                <div className="reader-ai-card">
                  <div className="reader-ai-card-title">
                    <Sparkles size={14} /> AI 知识归纳（受控三层分面）
                  </div>
                  {article.classification.one_liner && (
                    <div style={{ fontSize: 13.5, lineHeight: 1.6, marginBottom: 10 }}>
                      {article.classification.one_liner}
                    </div>
                  )}
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: 6,
                      alignItems: "center",
                    }}
                  >
                    <span className="pill-domain" style={{ fontSize: 12 }}>
                      {article.classification.primary_domain_name} /{" "}
                      {article.classification.primary_subdomain_name}
                    </span>
                    {article.classification.secondary_domain_name && (
                      <span className="pill-domain" style={{ fontSize: 12, opacity: 0.85 }}>
                        副：{article.classification.secondary_domain_name} /{" "}
                        {article.classification.secondary_subdomain_name}
                      </span>
                    )}
                    <span className="pill-facet" style={{ fontSize: 12 }}>
                      {article.classification.content_type}
                    </span>
                    <span className="pill-facet" style={{ fontSize: 12 }}>
                      {article.classification.depth}
                    </span>
                    {article.classification.tags.map((t) => (
                      <button
                        key={t}
                        className="chip"
                        onClick={() => onFilterByTag(t)}
                      >
                        #{t}
                      </button>
                    ))}
                  </div>
                  {article.classification.memory_hooks.length > 0 && (
                    <div className="article-card-hooks" style={{ marginTop: 8 }}>
                      {article.classification.memory_hooks.map((h) => (
                        <span key={h} className="hook-badge">
                          记忆锚点：{h}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {article.asset_failures.length > 0 && (
                <div
                  style={{
                    marginTop: 12,
                    padding: "8px 12px",
                    borderRadius: 10,
                    background: "var(--md-accent-amber-bg)",
                    color: "var(--md-accent-amber)",
                    fontSize: 12,
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                  }}
                >
                  <AlertTriangle size={14} style={{ flexShrink: 0 }} />
                  <span>
                    提示：本文有 {article.asset_failures.length} 处原文图片因知乎源站失效或为空占位图未能离线保存，其余内容 100% 完整。
                  </span>
                </div>
              )}
            </header>

            {/* Full Original Article Body (100% preserved fidelity) */}
            <div
              ref={proseRef}
              className={`zhihu-prose ${prefs.fontFamily === "serif" ? "serif" : ""}`}
              style={{
                fontSize: prefs.fontSize,
                lineHeight: prefs.lineHeight,
              }}
              dangerouslySetInnerHTML={{ __html: article.reader_html }}
            />
          </div>
        </div>
      </div>

      {/* Text-selection floating Ask AI button */}
      {selectionPopup && (
        <button
          className="selection-popover"
          style={{ left: selectionPopup.x, top: selectionPopup.y }}
          onMouseDown={(e) => {
            e.preventDefault();
            onAskAiWithQuote(selectionPopup.text);
            setSelectionPopup(null);
            window.getSelection()?.removeAllRanges();
          }}
        >
          <Sparkles size={13} /> 划词问 AI
        </button>
      )}

      {/* Fullscreen Image Lightbox */}
      {lightboxSrc && (
        <div className="modal-backdrop" onClick={() => setLightboxSrc(null)}>
          <img
            src={lightboxSrc}
            alt="放大预览"
            className="lightbox-img"
            onClick={() => setLightboxSrc(null)}
          />
        </div>
      )}
    </div>
  );
}
