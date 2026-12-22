export interface OverviewStats {
  total_collections: number;
  total_articles: number;
  classified_articles: number;
  unclassified_articles: number;
  total_images: number;
  starred_articles: number;
  articles_with_chats: number;
  total_chat_sessions: number;
  has_taxonomy: boolean;
}

export interface AiConfigStatus {
  configured: boolean;
  masked_key: string;
  base_url: string;
  default_model: string;
  reasoner_model: string;
}

export interface CollectionSummary {
  collection_id: string;
  title: string;
  local_item_count: number;
  remote_item_count: number;
  is_public: boolean;
  is_following: boolean;
}

export interface SubdomainSummary {
  id: string;
  name: string;
  description: string;
  count: number;
}

export interface DomainSummary {
  id: string;
  name: string;
  description: string;
  count: number;
  subdomains: SubdomainSummary[];
}

export interface TagCount {
  tag: string;
  count: number;
}

export interface FacetCount {
  value: string;
  count: number;
}

export interface OverviewResponse {
  version: string;
  stats: OverviewStats;
  ai: AiConfigStatus;
  collections: CollectionSummary[];
  domains: DomainSummary[];
  tags: TagCount[];
  facets: {
    content_types: FacetCount[];
    depths: FacetCount[];
  };
}

export interface ArticleListItem {
  uid: string;
  title: string;
  author: string;
  article_type: string;
  source_url: string;
  voteup_count: number;
  comment_count: number;
  word_count: number;
  collections: string[];
  collection_names: string[];
  primary_domain_id: string | null;
  primary_domain_name: string | null;
  primary_subdomain_id: string | null;
  primary_subdomain_name: string | null;
  tags: string[];
  content_type: string | null;
  depth: string | null;
  one_liner: string;
  memory_hooks: string[];
  snippet: string;
  created_time: string | null;
  fetched_at: string | null;
  starred: boolean;
  last_opened_at: string | null;
  session_count: number;
}

export interface ArticleListResponse {
  total: number;
  page: number;
  page_size: number;
  items: ArticleListItem[];
}

export interface ArticleClassificationDetail {
  primary_domain_id: string;
  primary_domain_name: string;
  primary_subdomain_id: string;
  primary_subdomain_name: string;
  secondary_domain_id: string | null;
  secondary_domain_name: string | null;
  secondary_subdomain_id: string | null;
  secondary_subdomain_name: string | null;
  tags: string[];
  candidate_tags: string[];
  content_type: string;
  depth: string;
  one_liner: string;
  memory_hooks: string[];
}

export interface ChatSessionSummary {
  session_id: string;
  article_uid: string;
  title: string;
  model: string;
  message_count: number;
  last_message_preview: string;
  created_at: string;
  updated_at: string;
}

export interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  reasoning_content: string;
  quote: string;
  model: string;
  prompt_tokens: number;
  completion_tokens: number;
  created_at: string;
}

export interface ChatSessionDetail {
  session_id: string;
  article_uid: string;
  article_title: string;
  title: string;
  model: string;
  created_at: string;
  updated_at: string;
  messages: ChatMessageItem[];
}

export interface AssetFailureItem {
  url: string;
  category: string;
  http_status: number | null;
  reason: string;
  retryable: boolean;
}

export interface ArticleDetail {
  uid: string;
  source_id: string;
  article_type: string;
  title: string;
  author: {
    id: string;
    name: string;
    url_token: string;
    headline: string;
    avatar_url: string;
    profile_url: string;
  };
  column_title: string | null;
  source_url: string;
  voteup_count: number;
  comment_count: number;
  word_count: number;
  created_time: string | null;
  updated_time: string | null;
  fetched_at: string | null;
  reader_html: string;
  content_markdown: string;
  native_topics: string[];
  collections: { collection_id: string; title: string }[];
  classification: ArticleClassificationDetail | null;
  reading_meta: {
    uid: string;
    starred: boolean;
    last_opened_at: string | null;
    open_count: number;
    scroll_progress: number;
  };
  sessions: ChatSessionSummary[];
  asset_failures: AssetFailureItem[];
}

export interface FilterState {
  q: string;
  collection_id: string | null;
  domain_id: string | null;
  subdomain_id: string | null;
  tag: string | null;
  content_type: string | null;
  depth: string | null;
  article_type: string | null;
  starred: boolean;
  sort: "default" | "voteup" | "created" | "fetched" | "recent_read";
  page: number;
}

export type ReaderTheme = "light" | "paper" | "dark";

export interface ReaderPreferences {
  theme: ReaderTheme;
  fontSize: number;
  lineHeight: number;
  maxWidth: number;
  fontFamily: "sans" | "serif";
}
