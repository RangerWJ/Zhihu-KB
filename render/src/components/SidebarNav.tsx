import { useState } from "react";
import {
  Bookmark,
  ChevronDown,
  ChevronRight,
  Clock,
  Folder,
  Hash,
  Layers,
  Library,
  SlidersHorizontal,
} from "lucide-react";
import type { FilterState, OverviewResponse } from "../types/api";

interface SidebarNavProps {
  overview: OverviewResponse | null;
  filters: FilterState;
  onSelectFilter: (patch: Partial<FilterState>) => void;
  onResetFilters: () => void;
}

export function SidebarNav({
  overview,
  filters,
  onSelectFilter,
  onResetFilters,
}: SidebarNavProps) {
  const [expandedDomains, setExpandedDomains] = useState<Record<string, boolean>>({});

  const toggleDomain = (domainId: string) => {
    setExpandedDomains((prev) => ({ ...prev, [domainId]: !prev[domainId] }));
  };

  const isAllActive =
    !filters.collection_id &&
    !filters.domain_id &&
    !filters.tag &&
    !filters.content_type &&
    !filters.depth &&
    !filters.starred &&
    filters.sort !== "recent_read";

  return (
    <aside className="sidebar" aria-label="知识库导航">
      {/* Quick Views */}
      <div>
        <div className="sidebar-section-title">快速视图</div>
        <button
          className={`nav-item ${isAllActive ? "active" : ""}`}
          onClick={onResetFilters}
        >
          <span className="nav-item-left">
            <Library size={16} />
            <span className="nav-label">全部知识库</span>
          </span>
          <span className="nav-count">{overview?.stats.total_articles ?? 0}</span>
        </button>

        <button
          className={`nav-item ${filters.starred ? "active" : ""}`}
          onClick={() =>
            onSelectFilter({
              starred: !filters.starred,
              collection_id: null,
              domain_id: null,
              subdomain_id: null,
              tag: null,
              sort: "default",
              page: 1,
            })
          }
        >
          <span className="nav-item-left">
            <Bookmark size={16} />
            <span className="nav-label">标星精选</span>
          </span>
          <span className="nav-count">{overview?.stats.starred_articles ?? 0}</span>
        </button>

        <button
          className={`nav-item ${filters.sort === "recent_read" ? "active" : ""}`}
          onClick={() =>
            onSelectFilter({
              starred: false,
              collection_id: null,
              domain_id: null,
              subdomain_id: null,
              tag: null,
              sort: "recent_read",
              page: 1,
            })
          }
        >
          <span className="nav-item-left">
            <Clock size={16} />
            <span className="nav-label">最近阅读</span>
          </span>
        </button>
      </div>

      {/* Layer 1: AI Controlled Taxonomy Tree */}
      <div>
        <div className="sidebar-section-title">
          <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
            <Layers size={12} /> AI 受控领域树
          </span>
          <span>{overview?.stats.classified_articles ?? 0} 篇</span>
        </div>

        {overview && overview.domains.length > 0 ? (
          overview.domains.map((domain) => {
            const isDomainActive = filters.domain_id === domain.id && !filters.subdomain_id;
            const isOpen = expandedDomains[domain.id] ?? filters.domain_id === domain.id;
            return (
              <div key={domain.id}>
                <div style={{ display: "flex", alignItems: "center" }}>
                  <button
                    className="icon-btn"
                    style={{ width: 24, height: 24, flexShrink: 0 }}
                    onClick={() => toggleDomain(domain.id)}
                    aria-label={`展开 ${domain.name}`}
                  >
                    {isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                  </button>
                  <button
                    className={`nav-item ${isDomainActive ? "active" : ""}`}
                    style={{ paddingLeft: 6 }}
                    onClick={() =>
                      onSelectFilter({
                        domain_id: domain.id,
                        subdomain_id: null,
                        collection_id: null,
                        tag: null,
                        starred: false,
                        sort: "default",
                        page: 1,
                      })
                    }
                  >
                    <span className="nav-label">{domain.name}</span>
                    <span className="nav-count">{domain.count}</span>
                  </button>
                </div>

                {isOpen && (
                  <div className="sub-nav-list">
                    {domain.subdomains.map((sub) => {
                      const subActive =
                        filters.domain_id === domain.id && filters.subdomain_id === sub.id;
                      return (
                        <button
                          key={sub.id}
                          className={`nav-item sub-nav-item ${subActive ? "active" : ""}`}
                          onClick={() =>
                            onSelectFilter({
                              domain_id: domain.id,
                              subdomain_id: sub.id,
                              collection_id: null,
                              tag: null,
                              starred: false,
                              sort: "default",
                              page: 1,
                            })
                          }
                        >
                          <span className="nav-label">{sub.name}</span>
                          <span className="nav-count">{sub.count}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })
        ) : (
          <div
            style={{
              padding: "8px 12px",
              fontSize: 12,
              lineHeight: 1.55,
              color: "var(--md-ink-muted)",
            }}
          >
            尚未运行 AI 再分类。可在终端执行 <code>zhihu topic bootstrap</code>（或{" "}
            <code>init-default</code>）与 <code>zhihu topic classify</code> 生成受控分类树。
          </div>
        )}
      </div>

      {/* Layer 2: Canonical Topic Tags */}
      {overview && overview.tags.length > 0 && (
        <div>
          <div className="sidebar-section-title">
            <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <Hash size={12} /> 核心 Topic 标签
            </span>
          </div>
          <div className="tag-cloud">
            {overview.tags.slice(0, 28).map((item) => {
              const active = filters.tag === item.tag;
              return (
                <button
                  key={item.tag}
                  className={`chip ${active ? "active" : ""}`}
                  onClick={() =>
                    onSelectFilter({
                      tag: active ? null : item.tag,
                      page: 1,
                    })
                  }
                >
                  <span>#{item.tag}</span>
                  <span style={{ opacity: 0.7 }}>{item.count}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {/* Layer 3: Orthogonal Facets */}
      {overview && overview.stats.classified_articles > 0 && (
        <div>
          <div className="sidebar-section-title">
            <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <SlidersHorizontal size={12} /> 内容分面筛选
            </span>
          </div>
          <div className="tag-cloud">
            {overview.facets.content_types
              .filter((f) => f.count > 0)
              .map((ct) => {
                const active = filters.content_type === ct.value;
                return (
                  <button
                    key={ct.value}
                    className={`chip ${active ? "active" : ""}`}
                    onClick={() =>
                      onSelectFilter({
                        content_type: active ? null : ct.value,
                        page: 1,
                      })
                    }
                  >
                    {ct.value} ({ct.count})
                  </button>
                );
              })}
          </div>
          <div className="tag-cloud" style={{ marginTop: 4 }}>
            {overview.facets.depths
              .filter((f) => f.count > 0)
              .map((dp) => {
                const active = filters.depth === dp.value;
                return (
                  <button
                    key={dp.value}
                    className={`chip ${active ? "active" : ""}`}
                    onClick={() =>
                      onSelectFilter({
                        depth: active ? null : dp.value,
                        page: 1,
                      })
                    }
                  >
                    {dp.value} ({dp.count})
                  </button>
                );
              })}
          </div>
        </div>
      )}

      {/* Original Zhihu Collections */}
      <div>
        <div className="sidebar-section-title">知乎原收藏夹</div>
        {(overview?.collections ?? []).map((col) => {
          const active = filters.collection_id === col.collection_id;
          return (
            <button
              key={col.collection_id}
              className={`nav-item ${active ? "active" : ""}`}
              onClick={() =>
                onSelectFilter({
                  collection_id: col.collection_id,
                  domain_id: null,
                  subdomain_id: null,
                  tag: null,
                  starred: false,
                  sort: "default",
                  page: 1,
                })
              }
            >
              <span className="nav-item-left">
                <Folder size={15} />
                <span className="nav-label">{col.title}</span>
              </span>
              <span className="nav-count">{col.local_item_count}</span>
            </button>
          );
        })}
      </div>
    </aside>
  );
}
