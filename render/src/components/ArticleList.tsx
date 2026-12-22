import {
  Bookmark,
  ChevronLeft,
  ChevronRight,
  MessageSquare,
  ThumbsUp,
  X,
} from "lucide-react";
import type {
  ArticleListItem,
  ArticleListResponse,
  FilterState,
  OverviewResponse,
} from "../types/api";

interface ArticleListProps {
  data: ArticleListResponse | null;
  loading: boolean;
  overview: OverviewResponse | null;
  filters: FilterState;
  onSelectArticle: (uid: string) => void;
  onChangeFilter: (patch: Partial<FilterState>) => void;
  onResetFilters: () => void;
  onToggleStar: (item: ArticleListItem, e: React.MouseEvent) => void;
}

const TYPE_LABELS: Record<string, string> = {
  answer: "回答",
  article: "专栏",
  pin: "想法",
  zvideo: "视频",
};

export function ArticleList({
  data,
  loading,
  overview,
  filters,
  onSelectArticle,
  onChangeFilter,
  onResetFilters,
  onToggleStar,
}: ArticleListProps) {
  const resolveHeading = (): string => {
    if (filters.q.trim()) return `搜索：“${filters.q.trim()}”`;
    if (filters.starred) return "标星精选";
    if (filters.sort === "recent_read") return "最近阅读";
    if (filters.tag) return `#${filters.tag}`;
    if (filters.domain_id && overview) {
      const dom = overview.domains.find((d) => d.id === filters.domain_id);
      if (dom) {
        if (filters.subdomain_id) {
          const sub = dom.subdomains.find((s) => s.id === filters.subdomain_id);
          return sub ? `${dom.name} / ${sub.name}` : dom.name;
        }
        return dom.name;
      }
    }
    if (filters.collection_id && overview) {
      const col = overview.collections.find((c) => c.collection_id === filters.collection_id);
      if (col) return `收藏夹 · ${col.title}`;
    }
    return "全部知识库";
  };

  const total = data?.total ?? 0;
  const pageSize = data?.page_size ?? 24;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  const hasActiveFacetFilter = Boolean(
    filters.q.trim() ||
      filters.collection_id ||
      filters.domain_id ||
      filters.tag ||
      filters.content_type ||
      filters.depth ||
      filters.article_type ||
      filters.starred
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
      <div className="feed-header">
        <div className="feed-title-group">
          <h1>{resolveHeading()}</h1>
          <div className="feed-subtitle">
            共 {total} 篇匹配内容
            {filters.content_type ? ` · 形态：${filters.content_type}` : ""}
            {filters.depth ? ` · 深度：${filters.depth}` : ""}
          </div>
        </div>

        <div className="feed-controls">
          <select
            className="m3-select"
            value={filters.article_type ?? ""}
            onChange={(e) =>
              onChangeFilter({ article_type: e.target.value || null, page: 1 })
            }
            aria-label="按内容类型筛选"
          >
            <option value="">全部形式</option>
            <option value="answer">知乎回答</option>
            <option value="article">专栏文章</option>
            <option value="pin">知乎想法</option>
          </select>

          <select
            className="m3-select"
            value={filters.sort}
            onChange={(e) =>
              onChangeFilter({
                sort: e.target.value as FilterState["sort"],
                page: 1,
              })
            }
            aria-label="排序方式"
          >
            <option value="default">{filters.q.trim() ? "按相关度排序" : "按赞同数优先"}</option>
            <option value="voteup">按赞同数降序</option>
            <option value="created">按发布时间降序</option>
            <option value="fetched">按归档时间降序</option>
            <option value="recent_read">按最近阅读</option>
          </select>

          {hasActiveFacetFilter && (
            <button className="m3-btn" onClick={onResetFilters}>
              <X size={14} /> 清除筛选
            </button>
          )}
        </div>
      </div>

      <div className="feed-scroll">
        {loading && !data ? (
          <div className="empty-state">正在加载本地知识库...</div>
        ) : !data || data.items.length === 0 ? (
          <div className="empty-state">
            <div style={{ fontSize: 16, fontWeight: 600, marginBottom: 6 }}>
              没有找到匹配的文章
            </div>
            <div style={{ fontSize: 13 }}>
              可以尝试更换搜索关键词、回忆文中的案例/人名，或清除左侧筛选条件。
            </div>
          </div>
        ) : (
          <div className="article-grid">
            {data.items.map((item) => (
              <article
                key={item.uid}
                className="article-card"
                onClick={() => onSelectArticle(item.uid)}
              >
                <div className="article-card-top">
                  <h2 className="article-card-title">{item.title}</h2>
                  <button
                    className={`icon-btn ${item.starred ? "active" : ""}`}
                    style={{ width: 32, height: 32, flexShrink: 0 }}
                    onClick={(e) => onToggleStar(item, e)}
                    title={item.starred ? "取消标星" : "标星收藏"}
                  >
                    <Bookmark
                      size={16}
                      fill={item.starred ? "currentColor" : "none"}
                    />
                  </button>
                </div>

                {(item.one_liner || item.snippet) && (
                  <p className="article-card-oneliner">
                    {item.one_liner || item.snippet}
                  </p>
                )}

                {item.memory_hooks.length > 0 && (
                  <div className="article-card-hooks">
                    {item.memory_hooks.slice(0, 5).map((hook) => (
                      <span key={hook} className="hook-badge">
                        记忆锚点：{hook}
                      </span>
                    ))}
                  </div>
                )}

                <div className="article-card-meta">
                  <span>{TYPE_LABELS[item.article_type] ?? item.article_type}</span>
                  <span>{item.author || "匿名用户"}</span>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <ThumbsUp size={12} /> {item.voteup_count.toLocaleString()}
                  </span>
                  <span>约 {Math.max(1, Math.round(item.word_count / 450))} 分钟阅读</span>

                  {item.primary_domain_name && (
                    <span className="pill-domain">
                      {item.primary_domain_name}
                      {item.primary_subdomain_name ? ` / ${item.primary_subdomain_name}` : ""}
                    </span>
                  )}

                  {item.content_type && <span className="pill-facet">{item.content_type}</span>}
                  {item.depth && <span className="pill-facet">{item.depth}</span>}

                  {item.tags.slice(0, 4).map((t) => (
                    <span
                      key={t}
                      className="chip"
                      style={{ padding: "1px 8px", fontSize: 11.5 }}
                      onClick={(e) => {
                        e.stopPropagation();
                        onChangeFilter({ tag: t, page: 1 });
                      }}
                    >
                      #{t}
                    </span>
                  ))}

                  {item.collection_names.length > 0 && (
                    <span style={{ opacity: 0.8 }}>
                      夹：{item.collection_names.join("、")}
                    </span>
                  )}

                  {item.session_count > 0 && (
                    <span className="pill-chat">
                      <MessageSquare size={12} /> {item.session_count} 组 AI 对话
                    </span>
                  )}
                </div>
              </article>
            ))}

            {totalPages > 1 && (
              <div className="pagination-bar">
                <button
                  className="m3-btn"
                  disabled={filters.page <= 1}
                  onClick={() => onChangeFilter({ page: Math.max(1, filters.page - 1) })}
                >
                  <ChevronLeft size={15} /> 上一页
                </button>
                <span style={{ fontSize: 13, color: "var(--md-ink-secondary)" }}>
                  第 {filters.page} / {totalPages} 页
                </span>
                <button
                  className="m3-btn"
                  disabled={filters.page >= totalPages}
                  onClick={() =>
                    onChangeFilter({ page: Math.min(totalPages, filters.page + 1) })
                  }
                >
                  下一页 <ChevronRight size={15} />
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
