"""Models for the Controlled 3-Layer Faceted Taxonomy (`zhihu/topic/`)."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field

from zhihu_kb.models.article import ArticleType, utc_now


class ContentType(str, Enum):
    PRINCIPLE = "原理科普"
    HOW_TO = "实操指南"
    DEEP_ANALYSIS = "深度长评"
    EXPERIENCE = "经验复盘"
    CASE_STUDY = "案例拆解"
    OPINION = "观点洞察"
    RESOURCE_LIST = "书单资源"


class ReadingDepth(str, Enum):
    INTRO = "入门概览"
    INTERMEDIATE = "进阶专题"
    HARDCORE = "硬核深度"


class SubdomainSpec(BaseModel):
    id: str
    name: str
    description: str = ""
    canonical_tags: list[str] = Field(default_factory=list)


class DomainSpec(BaseModel):
    id: str
    name: str
    description: str = ""
    subdomains: list[SubdomainSpec] = Field(default_factory=list)


class CandidateTagState(BaseModel):
    """Staging/quarantine record preventing one-off tags from polluting canonical topics."""

    tag: str
    hit_count: int = 0
    article_uids: list[str] = Field(default_factory=list)
    suggested_domain_id: str = ""
    suggested_subdomain_id: str = ""
    first_seen_at: datetime = Field(default_factory=utc_now)


class TaxonomySchema(BaseModel):
    """Controlled vocabulary stored at `zhihu/topic/taxonomy.json`."""

    schema_version: int = 1
    locked: bool = True
    min_cluster_size: int = 3
    source: str = "bootstrap"  # "bootstrap" | "default" | "manual"
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    domains: list[DomainSpec] = Field(default_factory=list)
    # Variant (normalized lowercase) -> canonical tag name
    synonyms: dict[str, str] = Field(default_factory=dict)
    # Quarantine pool for newly proposed tags awaiting `min_cluster_size` hits
    candidate_tags: dict[str, CandidateTagState] = Field(default_factory=dict)

    def get_domain(self, domain_id: str) -> DomainSpec | None:
        for d in self.domains:
            if d.id == domain_id:
                return d
        return None

    def get_subdomain(self, domain_id: str, subdomain_id: str) -> tuple[DomainSpec, SubdomainSpec] | None:
        domain = self.get_domain(domain_id)
        if domain is None:
            return None
        for sub in domain.subdomains:
            if sub.id == subdomain_id:
                return domain, sub
        return None

    def find_by_name_or_id(self, domain_key: str, subdomain_key: str) -> tuple[DomainSpec, SubdomainSpec] | None:
        d_norm = (domain_key or "").strip().lower()
        s_norm = (subdomain_key or "").strip().lower()
        for domain in self.domains:
            if domain.id.lower() == d_norm or domain.name.lower() == d_norm:
                for sub in domain.subdomains:
                    if sub.id.lower() == s_norm or sub.name.lower() == s_norm:
                        return domain, sub
        # Secondary fallback: locate subdomain uniquely across all domains
        for domain in self.domains:
            for sub in domain.subdomains:
                if sub.id.lower() == s_norm or sub.name.lower() == s_norm:
                    return domain, sub
        return None

    def all_canonical_tags_map(self) -> dict[str, str]:
        """Return `{lowercase_tag: canonical_display_tag}` across all domains."""
        mapping: dict[str, str] = {}
        for domain in self.domains:
            for sub in domain.subdomains:
                for tag in sub.canonical_tags:
                    cleaned = tag.strip()
                    if cleaned:
                        mapping.setdefault(cleaned.lower(), cleaned)
        return mapping

    def canonical_tags_for_domain(self, domain_id: str) -> list[str]:
        domain = self.get_domain(domain_id)
        if not domain:
            return []
        tags: list[str] = []
        seen: set[str] = set()
        for sub in domain.subdomains:
            for tag in sub.canonical_tags:
                key = tag.strip().lower()
                if key and key not in seen:
                    seen.add(key)
                    tags.append(tag.strip())
        return tags

    def normalize_tag(self, raw_tag: str) -> str:
        """Apply whitespace normalization, synonym folding, and canonical casing."""
        cleaned = " ".join((raw_tag or "").strip().split())
        if not cleaned:
            return ""
        # Check synonym map (case-insensitive)
        lowered = cleaned.lower()
        syn_lower_map = {k.strip().lower(): v.strip() for k, v in self.synonyms.items() if k.strip() and v.strip()}
        if lowered in syn_lower_map:
            cleaned = syn_lower_map[lowered]
            lowered = cleaned.lower()
        canonical_map = self.all_canonical_tags_map()
        if lowered in canonical_map:
            return canonical_map[lowered]
        return cleaned


class ArticleClassification(BaseModel):
    """Structured 3-layer classification output for a single archived article."""

    uid: str
    title: str
    author: str = ""
    article_type: ArticleType = ArticleType.ANSWER
    source_url: str = ""
    resource_json: str = ""
    resource_md: str = ""

    # Layer 1: Controlled 2-level primary (+ optional cross-disciplinary secondary) domain
    primary_domain_id: str
    primary_domain_name: str
    primary_subdomain_id: str
    primary_subdomain_name: str
    secondary_domain_id: str | None = None
    secondary_domain_name: str | None = None
    secondary_subdomain_id: str | None = None
    secondary_subdomain_name: str | None = None

    # Layer 2: Controlled topic tags (2-4 canonical) + staged candidates
    tags: list[str] = Field(default_factory=list)
    candidate_tags: list[str] = Field(default_factory=list)

    # Layer 3: Orthogonal facets & nonlinear memory hooks
    content_type: ContentType = ContentType.OPINION
    depth: ReadingDepth = ReadingDepth.INTERMEDIATE
    one_liner: str = ""
    memory_hooks: list[str] = Field(default_factory=list)

    classified_at: datetime = Field(default_factory=utc_now)
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0


class TopicIndexEntry(BaseModel):
    """Space-efficient index entry stored in `zhihu/topic/domains/*.json` & `tags/*.json`."""

    uid: str
    title: str
    author: str = ""
    article_type: ArticleType = ArticleType.ANSWER
    primary_domain: str = ""
    primary_subdomain: str = ""
    tags: list[str] = Field(default_factory=list)
    content_type: ContentType = ContentType.OPINION
    depth: ReadingDepth = ReadingDepth.INTERMEDIATE
    one_liner: str = ""
    memory_hooks: list[str] = Field(default_factory=list)
    resource_json: str
    resource_md: str
    source_url: str = ""


class TopicIndexTable(BaseModel):
    """One lightweight index file under `zhihu/topic/domains/` or `zhihu/topic/tags/`."""

    schema_version: int = 1
    kind: str  # "domain" | "tag"
    key: str
    label: str
    parent_label: str = ""
    updated_at: datetime = Field(default_factory=utc_now)
    item_count: int = 0
    items: list[TopicIndexEntry] = Field(default_factory=list)


class ArticleClassificationIndex(BaseModel):
    """Master classification record stored at `zhihu/topic/index_by_article.json`."""

    schema_version: int = 1
    updated_at: datetime = Field(default_factory=utc_now)
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    articles: dict[str, ArticleClassification] = Field(default_factory=dict)


class TopicManifestItem(BaseModel):
    key: str
    label: str
    parent_key: str = ""
    parent_label: str = ""
    file_path: str
    item_count: int = 0


class TopicManifest(BaseModel):
    """Fast summary manifest at `zhihu/topic/manifest.json`."""

    schema_version: int = 1
    updated_at: datetime = Field(default_factory=utc_now)
    classified_count: int = 0
    domains: list[TopicManifestItem] = Field(default_factory=list)
    tags: list[TopicManifestItem] = Field(default_factory=list)
