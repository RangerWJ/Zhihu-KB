"""Persistent storage for `zhihu/topic/` taxonomy schema and lightweight tag/domain index tables."""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from zhihu_kb.models.article import utc_now
from zhihu_kb.models.taxonomy import (
    ArticleClassification,
    ArticleClassificationIndex,
    TaxonomySchema,
    TopicIndexEntry,
    TopicIndexTable,
    TopicManifest,
    TopicManifestItem,
)

_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def sanitize_topic_filename(name: str, max_len: int = 80) -> str:
    cleaned = _ILLEGAL_CHARS.sub("_", (name or "").strip()).strip(" ._")
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = "topic"
    return cleaned[:max_len]


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _dump_json(model: Any) -> str:
    return json.dumps(model.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


class TopicStore:
    """Manages `zhihu/topic/` taxonomy definition, article classification map, and lightweight index tables."""

    def __init__(self, topic_dir: Path) -> None:
        self.topic_dir = topic_dir
        self.taxonomy_path = self.topic_dir / "taxonomy.json"
        self.article_index_path = self.topic_dir / "index_by_article.json"
        self.manifest_path = self.topic_dir / "manifest.json"
        self.domains_dir = self.topic_dir / "domains"
        self.tags_dir = self.topic_dir / "tags"

        self.topic_dir.mkdir(parents=True, exist_ok=True)
        self.domains_dir.mkdir(parents=True, exist_ok=True)
        self.tags_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Taxonomy Schema (`taxonomy.json`)
    # ------------------------------------------------------------------

    def has_taxonomy(self) -> bool:
        return self.taxonomy_path.exists()

    def load_taxonomy(self) -> TaxonomySchema | None:
        if not self.taxonomy_path.exists():
            return None
        return TaxonomySchema.model_validate_json(self.taxonomy_path.read_text(encoding="utf-8"))

    def save_taxonomy(self, taxonomy: TaxonomySchema) -> None:
        taxonomy.updated_at = utc_now()
        _atomic_write_text(self.taxonomy_path, _dump_json(taxonomy))

    # ------------------------------------------------------------------
    # Article Classifications (`index_by_article.json`)
    # ------------------------------------------------------------------

    def load_article_index(self) -> ArticleClassificationIndex:
        if not self.article_index_path.exists():
            return ArticleClassificationIndex()
        return ArticleClassificationIndex.model_validate_json(
            self.article_index_path.read_text(encoding="utf-8")
        )

    def save_article_index(self, index: ArticleClassificationIndex) -> None:
        index.updated_at = utc_now()
        _atomic_write_text(self.article_index_path, _dump_json(index))

    def load_manifest(self) -> TopicManifest | None:
        if not self.manifest_path.exists():
            return None
        return TopicManifest.model_validate_json(self.manifest_path.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Lightweight index table generation (`domains/*.json` & `tags/*.json`)
    # ------------------------------------------------------------------

    def rebuild_index_tables(
        self,
        taxonomy: TaxonomySchema | None = None,
        article_index: ArticleClassificationIndex | None = None,
    ) -> TopicManifest:
        """Regenerate all lightweight domain/tag tables and `manifest.json` from source of truth."""
        taxonomy = taxonomy or self.load_taxonomy()
        article_index = article_index or self.load_article_index()

        # Retroactively promote any candidate_tag that is now in canonical tags
        canonical_map = taxonomy.all_canonical_tags_map() if taxonomy else {}
        index_mutated = False
        if canonical_map:
            for cls in article_index.articles.values():
                if not cls.candidate_tags:
                    continue
                remaining: list[str] = []
                for ctag in cls.candidate_tags:
                    norm = taxonomy.normalize_tag(ctag) if taxonomy else ctag
                    if norm.lower() in canonical_map:
                        canon = canonical_map[norm.lower()]
                        if canon not in cls.tags and len(cls.tags) < 5:
                            cls.tags.append(canon)
                        index_mutated = True
                    else:
                        remaining.append(ctag)
                if len(remaining) != len(cls.candidate_tags):
                    cls.candidate_tags = remaining
                    index_mutated = True
        if index_mutated:
            self.save_article_index(article_index)

        domain_buckets: dict[tuple[str, str], list[TopicIndexEntry]] = {}
        domain_meta: dict[tuple[str, str], tuple[str, str]] = {}
        tag_buckets: dict[str, list[TopicIndexEntry]] = {}

        if taxonomy:
            for d in taxonomy.domains:
                for sub in d.subdomains:
                    domain_meta[(d.id, sub.id)] = (d.name, sub.name)

        for cls in article_index.articles.values():
            entry = self._to_index_entry(cls)

            # Primary domain bucket
            p_key = (cls.primary_domain_id, cls.primary_subdomain_id)
            domain_buckets.setdefault(p_key, []).append(entry)
            domain_meta.setdefault(p_key, (cls.primary_domain_name, cls.primary_subdomain_name))

            # Optional secondary cross-disciplinary domain bucket
            if cls.secondary_domain_id and cls.secondary_subdomain_id:
                s_key = (cls.secondary_domain_id, cls.secondary_subdomain_id)
                if s_key != p_key:
                    domain_buckets.setdefault(s_key, []).append(entry)
                    domain_meta.setdefault(
                        s_key,
                        (cls.secondary_domain_name or cls.secondary_domain_id, cls.secondary_subdomain_name or cls.secondary_subdomain_id),
                    )

            # Canonical topic tags
            for tag in cls.tags:
                clean_tag = tag.strip()
                if clean_tag:
                    tag_buckets.setdefault(clean_tag, []).append(entry)

        # Clean stale JSON files before writing fresh tables
        for folder in (self.domains_dir, self.tags_dir):
            for old in folder.glob("*.json"):
                try:
                    old.unlink()
                except OSError:
                    pass

        manifest = TopicManifest(classified_count=len(article_index.articles))

        # Write `domains/<domain_id>__<subdomain_id>.json`
        for (d_id, s_id), items in sorted(domain_buckets.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            d_name, s_name = domain_meta.get((d_id, s_id), (d_id, s_id))
            fname = f"{sanitize_topic_filename(d_id)}__{sanitize_topic_filename(s_id)}.json"
            table = TopicIndexTable(
                kind="domain",
                key=f"{d_id}/{s_id}",
                label=s_name,
                parent_label=d_name,
                item_count=len(items),
                items=items,
            )
            _atomic_write_text(self.domains_dir / fname, _dump_json(table))
            manifest.domains.append(
                TopicManifestItem(
                    key=f"{d_id}/{s_id}",
                    label=s_name,
                    parent_key=d_id,
                    parent_label=d_name,
                    file_path=f"domains/{fname}",
                    item_count=len(items),
                )
            )

        # Write `tags/<tag>.json` (deduplicate filename collisions deterministically)
        used_tag_files: set[str] = set()
        for tag_name, items in sorted(tag_buckets.items(), key=lambda kv: (-len(kv[1]), kv[0].lower())):
            base = sanitize_topic_filename(tag_name)
            fname = f"{base}.json"
            suffix = 2
            while fname.lower() in used_tag_files:
                fname = f"{base}_{suffix}.json"
                suffix += 1
            used_tag_files.add(fname.lower())

            table = TopicIndexTable(
                kind="tag",
                key=tag_name,
                label=tag_name,
                item_count=len(items),
                items=items,
            )
            _atomic_write_text(self.tags_dir / fname, _dump_json(table))
            manifest.tags.append(
                TopicManifestItem(
                    key=tag_name,
                    label=tag_name,
                    file_path=f"tags/{fname}",
                    item_count=len(items),
                )
            )

        _atomic_write_text(self.manifest_path, _dump_json(manifest))
        return manifest

    @staticmethod
    def _to_index_entry(cls: ArticleClassification) -> TopicIndexEntry:
        return TopicIndexEntry(
            uid=cls.uid,
            title=cls.title,
            author=cls.author,
            article_type=cls.article_type,
            primary_domain=cls.primary_domain_name,
            primary_subdomain=cls.primary_subdomain_name,
            tags=list(cls.tags),
            content_type=cls.content_type,
            depth=cls.depth,
            one_liner=cls.one_liner,
            memory_hooks=list(cls.memory_hooks),
            resource_json=cls.resource_json or f"../resource/_articles/{cls.uid}/article.json",
            resource_md=cls.resource_md or f"../resource/_articles/{cls.uid}/article.md",
            source_url=cls.source_url,
        )
