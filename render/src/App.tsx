import { useCallback, useEffect, useRef, useState } from "react";
import { AiCompanionDrawer } from "./components/AiCompanionDrawer";
import { ArticleList } from "./components/ArticleList";
import { ArticleReader } from "./components/ArticleReader";
import { SettingsModal } from "./components/SettingsModal";
import { SidebarNav } from "./components/SidebarNav";
import { TopSearchBar } from "./components/TopSearchBar";
import {
  fetchArticleDetail,
  fetchArticles,
  fetchOverview,
  recordOpen,
  toggleStar,
} from "./services/api";
import type {
  ArticleDetail,
  ArticleListItem,
  ArticleListResponse,
  FilterState,
  OverviewResponse,
  ReaderPreferences,
  ReaderTheme,
} from "./types/api";

const INITIAL_FILTERS: FilterState = {
  q: "",
  collection_id: null,
  domain_id: null,
  subdomain_id: null,
  tag: null,
  content_type: null,
  depth: null,
  article_type: null,
  starred: false,
  sort: "default",
  page: 1,
};

const DEFAULT_PREFS: ReaderPreferences = {
  theme: "light",
  fontSize: 16,
  lineHeight: 1.8,
  maxWidth: 760,
  fontFamily: "sans",
};

function loadPrefs(): ReaderPreferences {
  try {
    const raw = localStorage.getItem("zhihu_kb_reader_prefs");
    if (raw) return { ...DEFAULT_PREFS, ...JSON.parse(raw) };
  } catch {
    // ignore
  }
  return DEFAULT_PREFS;
}

export function App() {
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [filters, setFilters] = useState<FilterState>(INITIAL_FILTERS);
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [listData, setListData] = useState<ArticleListResponse | null>(null);
  const [listLoading, setListLoading] = useState(true);

  const [selectedUid, setSelectedUid] = useState<string | null>(null);
  const [articleDetail, setArticleDetail] = useState<ArticleDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [aiDrawerOpen, setAiDrawerOpen] = useState(false);
  const [pendingQuote, setPendingQuote] = useState("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [prefs, setPrefs] = useState<ReaderPreferences>(loadPrefs);

  const scrollSaveTimer = useRef<number | null>(null);

  // Sync theme attribute on document root & persist preferences
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", prefs.theme);
    try {
      localStorage.setItem("zhihu_kb_reader_prefs", JSON.stringify(prefs));
    } catch {
      // ignore
    }
  }, [prefs]);

  const loadOverview = useCallback(() => {
    fetchOverview().then(setOverview).catch(console.error);
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  // Debounce search text
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(filters.q);
    }, 220);
    return () => window.clearTimeout(timer);
  }, [filters.q]);

  // Load article feed whenever filters or debouncedQuery change
  const loadArticles = useCallback(() => {
    setListLoading(true);
    fetchArticles({ ...filters, q: debouncedQuery })
      .then(setListData)
      .catch(console.error)
      .finally(() => setListLoading(false));
  }, [filters, debouncedQuery]);

  useEffect(() => {
    loadArticles();
  }, [loadArticles]);

  // Load selected article detail
  useEffect(() => {
    if (!selectedUid) {
      setArticleDetail(null);
      return;
    }
    let cancelled = false;
    setDetailLoading(true);
    fetchArticleDetail(selectedUid)
      .then((detail) => {
        if (!cancelled) {
          setArticleDetail(detail);
          setPendingQuote("");
          recordOpen(selectedUid).catch(() => {});
        }
      })
      .catch(console.error)
      .finally(() => {
        if (!cancelled) setDetailLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedUid]);

  const handleUpdateFilter = (patch: Partial<FilterState>) => {
    setSelectedUid(null);
    setFilters((prev) => ({ ...prev, ...patch }));
  };

  const handleResetFilters = () => {
    setSelectedUid(null);
    setFilters(INITIAL_FILTERS);
  };

  const handleCycleTheme = () => {
    const order: ReaderTheme[] = ["light", "paper", "dark"];
    const next = order[(order.indexOf(prefs.theme) + 1) % order.length];
    setPrefs((prev) => ({ ...prev, theme: next }));
  };

  const handleToggleStarFromList = async (item: ArticleListItem, e: React.MouseEvent) => {
    e.stopPropagation();
    const next = !item.starred;
    await toggleStar(item.uid, next);
    setListData((prev) =>
      prev
        ? {
            ...prev,
            items: prev.items.map((it) =>
              it.uid === item.uid ? { ...it, starred: next } : it
            ),
          }
        : prev
    );
    loadOverview();
  };

  const handleToggleStarFromReader = async () => {
    if (!articleDetail) return;
    const next = !articleDetail.reading_meta.starred;
    await toggleStar(articleDetail.uid, next);
    setArticleDetail((prev) =>
      prev
        ? { ...prev, reading_meta: { ...prev.reading_meta, starred: next } }
        : prev
    );
    loadOverview();
    loadArticles();
  };

  const handleAskAiWithQuote = (quote: string) => {
    setPendingQuote(quote);
    setAiDrawerOpen(true);
  };

  const handleProgressChange = (pct: number) => {
    if (!selectedUid) return;
    if (scrollSaveTimer.current) window.clearTimeout(scrollSaveTimer.current);
    scrollSaveTimer.current = window.setTimeout(() => {
      recordOpen(selectedUid, pct).catch(() => {});
    }, 1200);
  };

  return (
    <div className="app-shell">
      <TopSearchBar
        query={filters.q}
        onQueryChange={(q) => {
          setSelectedUid(null);
          setFilters((prev) => ({ ...prev, q, page: 1 }));
        }}
        onResetHome={handleResetFilters}
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => setSidebarOpen((v) => !v)}
        theme={prefs.theme}
        onCycleTheme={handleCycleTheme}
        onOpenSettings={() => setSettingsOpen(true)}
        aiStatus={overview?.ai}
        totalArticles={overview?.stats.total_articles ?? 0}
        classifiedArticles={overview?.stats.classified_articles ?? 0}
      />

      <div className="workspace-body">
        {sidebarOpen && (
          <SidebarNav
            overview={overview}
            filters={filters}
            onSelectFilter={handleUpdateFilter}
            onResetFilters={handleResetFilters}
          />
        )}

        <main className="main-pane">
          {selectedUid ? (
            detailLoading || !articleDetail ? (
              <div className="empty-state">正在加载原文与离线图片...</div>
            ) : (
              <ArticleReader
                article={articleDetail}
                prefs={prefs}
                onUpdatePrefs={(patch) => setPrefs((prev) => ({ ...prev, ...patch }))}
                onBack={() => setSelectedUid(null)}
                onToggleStar={handleToggleStarFromReader}
                onToggleAiDrawer={() => setAiDrawerOpen((v) => !v)}
                aiDrawerOpen={aiDrawerOpen}
                onAskAiWithQuote={handleAskAiWithQuote}
                onFilterByTag={(tag) => handleUpdateFilter({ tag, page: 1 })}
                onProgressChange={handleProgressChange}
              />
            )
          ) : (
            <ArticleList
              data={listData}
              loading={listLoading}
              overview={overview}
              filters={filters}
              onSelectArticle={(uid) => setSelectedUid(uid)}
              onChangeFilter={(patch) => setFilters((prev) => ({ ...prev, ...patch }))}
              onResetFilters={handleResetFilters}
              onToggleStar={handleToggleStarFromList}
            />
          )}
        </main>

        {selectedUid && articleDetail && aiDrawerOpen && (
          <AiCompanionDrawer
            article={articleDetail}
            aiStatus={overview?.ai}
            pendingQuote={pendingQuote}
            onClearQuote={() => setPendingQuote("")}
            onOpenSettings={() => setSettingsOpen(true)}
            onSessionsChanged={() => {
              loadOverview();
              fetchArticleDetail(articleDetail.uid)
                .then((fresh) => setArticleDetail(fresh))
                .catch(() => {});
            }}
            onClose={() => setAiDrawerOpen(false)}
          />
        )}
      </div>

      {settingsOpen && (
        <SettingsModal
          aiStatus={overview?.ai}
          stats={overview?.stats}
          onClose={() => setSettingsOpen(false)}
          onSaved={() => {
            loadOverview();
            loadArticles();
          }}
        />
      )}
    </div>
  );
}
export default App;
