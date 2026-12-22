import { useEffect, useRef } from "react";
import {
  Menu,
  Moon,
  Search,
  Settings,
  Sparkles,
  Sun,
  BookOpenText,
  X,
} from "lucide-react";
import type { AiConfigStatus, ReaderTheme } from "../types/api";

interface TopSearchBarProps {
  query: string;
  onQueryChange: (q: string) => void;
  onResetHome: () => void;
  sidebarOpen: boolean;
  onToggleSidebar: () => void;
  theme: ReaderTheme;
  onCycleTheme: () => void;
  onOpenSettings: () => void;
  aiStatus?: AiConfigStatus;
  totalArticles: number;
  classifiedArticles: number;
}

export function TopSearchBar({
  query,
  onQueryChange,
  onResetHome,
  onToggleSidebar,
  theme,
  onCycleTheme,
  onOpenSettings,
  aiStatus,
  totalArticles,
  classifiedArticles,
}: TopSearchBarProps) {
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (
        e.key === "/" &&
        document.activeElement?.tagName !== "INPUT" &&
        document.activeElement?.tagName !== "TEXTAREA"
      ) {
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const themeIcon =
    theme === "dark" ? (
      <Moon size={18} />
    ) : theme === "paper" ? (
      <BookOpenText size={18} />
    ) : (
      <Sun size={18} />
    );

  const themeTitle =
    theme === "light"
      ? "当前：纯净亮白（点击切换护眼暖纸）"
      : theme === "paper"
      ? "当前：护眼暖纸（点击切换深色）"
      : "当前：深色模式（点击切换亮白）";

  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          className="icon-btn"
          onClick={onToggleSidebar}
          title="折叠/展开导航栏"
          aria-label="Toggle sidebar"
        >
          <Menu size={20} />
        </button>
        <div className="brand-mark" onClick={onResetHome} title="回到全部收藏">
          <span className="brand-icon">知</span>
          <div>
            <div className="brand-title">知乎知识库</div>
            <div className="brand-sub">
              {totalArticles} 篇本地归档
              {classifiedArticles > 0 ? ` · ${classifiedArticles} 已归类` : ""}
            </div>
          </div>
        </div>
      </div>

      <div className="search-pill" role="search">
        <Search size={18} style={{ color: "var(--md-ink-muted)", flexShrink: 0 }} />
        <input
          ref={inputRef}
          type="text"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder="搜索标题、正文、记忆锚点或标签（支持中英文混合秒搜）..."
          aria-label="搜索知识库"
        />
        {query ? (
          <button
            className="icon-btn"
            style={{ width: 28, height: 28 }}
            onClick={() => onQueryChange("")}
            title="清空搜索"
          >
            <X size={15} />
          </button>
        ) : (
          <span className="kbd-hint">/</span>
        )}
      </div>

      <div className="topbar-right">
        <button className="icon-btn" onClick={onCycleTheme} title={themeTitle}>
          {themeIcon}
        </button>
        <button
          className="m3-btn"
          onClick={onOpenSettings}
          title="DeepSeek API 与本地索引设置"
        >
          <Sparkles
            size={15}
            style={{
              color: aiStatus?.configured ? "var(--md-accent-green)" : "var(--md-accent-amber)",
            }}
          />
          <span>{aiStatus?.configured ? "DeepSeek 已就绪" : "配置 DeepSeek"}</span>
          <Settings size={14} style={{ color: "var(--md-ink-muted)" }} />
        </button>
      </div>
    </header>
  );
}
