import { useState } from "react";
import { RefreshCw, Save, X } from "lucide-react";
import { rebuildSearchIndex, updateDeepSeekSettings } from "../services/api";
import type { AiConfigStatus, OverviewStats } from "../types/api";

interface SettingsModalProps {
  aiStatus?: AiConfigStatus;
  stats?: OverviewStats;
  onClose: () => void;
  onSaved: () => void;
}

export function SettingsModal({ aiStatus, stats, onClose, onSaved }: SettingsModalProps) {
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState(aiStatus?.base_url || "https://api.deepseek.com");
  const [model, setModel] = useState(aiStatus?.default_model || "deepseek-chat");
  const [reasonerModel, setReasonerModel] = useState(
    aiStatus?.reasoner_model || "deepseek-reasoner"
  );
  const [saving, setSaving] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const handleSave = async () => {
    setSaving(true);
    setFeedback(null);
    try {
      const payload: {
        api_key?: string;
        base_url?: string;
        model?: string;
        reasoner_model?: string;
      } = { base_url: baseUrl, model, reasoner_model: reasonerModel };
      if (apiKey.trim()) payload.api_key = apiKey.trim();
      await updateDeepSeekSettings(payload);
      setApiKey("");
      setFeedback("已保存到本地 `zhihu/.env`（仅存本机，不会上传）。");
      onSaved();
    } catch (err) {
      setFeedback(`保存失败：${(err as Error).message}`);
    } finally {
      setSaving(false);
    }
  };

  const handleRebuild = async () => {
    setRebuilding(true);
    setFeedback(null);
    try {
      const res = await rebuildSearchIndex();
      setFeedback(`全文检索索引已重建完成（共 ${res.indexed_articles} 篇文章）。`);
      onSaved();
    } catch (err) {
      setFeedback(`重建失败：${(err as Error).message}`);
    } finally {
      setRebuilding(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <h2 style={{ margin: 0, fontSize: 18 }}>本地设置 · DeepSeek 与索引</h2>
          <button className="icon-btn" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        <div style={{ fontSize: 12.5, color: "var(--md-ink-secondary)", lineHeight: 1.55 }}>
          配置仅写入本机 <code>zhihu/.env</code>（已加入 <code>.gitignore</code>）。
          当前状态：
          <strong>
            {aiStatus?.configured ? `已配置 (${aiStatus.masked_key})` : "未配置 API Key"}
          </strong>
        </div>

        <label style={{ display: "flex", flexDirection: "column", gap: 5, fontSize: 13 }}>
          <span>DeepSeek API Key（留空则保持原值）</span>
          <input
            className="m3-input"
            type="password"
            placeholder="sk-..."
            value={apiKey}
            onChange={(e) => setApiKey(e.target.value)}
          />
        </label>

        <label style={{ display: "flex", flexDirection: "column", gap: 5, fontSize: 13 }}>
          <span>API Base URL</span>
          <input
            className="m3-input"
            type="text"
            value={baseUrl}
            onChange={(e) => setBaseUrl(e.target.value)}
          />
        </label>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
          <label style={{ display: "flex", flexDirection: "column", gap: 5, fontSize: 13 }}>
            <span>默认对话模型</span>
            <input
              className="m3-input"
              type="text"
              value={model}
              onChange={(e) => setModel(e.target.value)}
            />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 5, fontSize: 13 }}>
            <span>推理模型</span>
            <input
              className="m3-input"
              type="text"
              value={reasonerModel}
              onChange={(e) => setReasonerModel(e.target.value)}
            />
          </label>
        </div>

        <div
          style={{
            padding: "10px 12px",
            borderRadius: 12,
            background: "var(--md-surface-2)",
            fontSize: 12,
            lineHeight: 1.6,
            color: "var(--md-ink-secondary)",
          }}
        >
          <div style={{ fontWeight: 600, color: "var(--md-ink)", marginBottom: 4 }}>
            受控再分类 CLI 快捷指引（已分类 {stats?.classified_articles ?? 0} /{" "}
            {stats?.total_articles ?? 0} 篇）
          </div>
          <div>1. 生成个人受控分类树：<code>zhihu topic bootstrap</code>（或 <code>zhihu topic init-default</code>）</div>
          <div>2. 增量分类文章：<code>zhihu topic classify -n 50</code>（试跑 50 篇，满意后跑全量）</div>
          <div>3. 完成后点击下方“重建检索索引”即可在左侧看到完整 AI 领域树与记忆锚点。</div>
        </div>

        {feedback && (
          <div style={{ fontSize: 12.5, color: "var(--md-primary)", fontWeight: 500 }}>
            {feedback}
          </div>
        )}

        <div style={{ display: "flex", justifyContent: "space-between", gap: 10, marginTop: 4 }}>
          <button className="m3-btn" onClick={handleRebuild} disabled={rebuilding}>
            <RefreshCw size={14} /> {rebuilding ? "重建中..." : "重建检索索引"}
          </button>
          <div style={{ display: "flex", gap: 8 }}>
            <button className="m3-btn" onClick={onClose}>
              关闭
            </button>
            <button className="m3-btn m3-btn-primary" onClick={handleSave} disabled={saving}>
              <Save size={14} /> {saving ? "保存中..." : "保存配置"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
