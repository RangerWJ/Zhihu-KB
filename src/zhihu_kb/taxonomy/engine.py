"""Controlled 3-Layer Faceted Taxonomy Engine (Bootstrap -> Closed-Set Classification -> Governance)."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from zhihu_kb.ai.deepseek_client import DeepSeekClient
from zhihu_kb.config import Settings
from zhihu_kb.models.article import ArticleRecord
from zhihu_kb.models.taxonomy import (
    ArticleClassification,
    CandidateTagState,
    ContentType,
    DomainSpec,
    ReadingDepth,
    SubdomainSpec,
    TaxonomySchema,
)
from zhihu_kb.storage.resource_store import ResourceStore
from zhihu_kb.taxonomy.store import TopicStore

ProgressCallback = Callable[[str], None]


@dataclass
class ClassificationRunReport:
    total_candidates: int = 0
    classified_now: int = 0
    skipped_existing: int = 0
    failed_count: int = 0
    promoted_tags: list[str] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class TaxonomyAuditReport:
    total_archive_articles: int = 0
    classified_articles: int = 0
    unclassified_articles: int = 0
    total_domains: int = 0
    total_subdomains: int = 0
    total_canonical_tags: int = 0
    candidate_pool_size: int = 0
    near_promotion_tags: list[tuple[str, int]] = field(default_factory=list)
    empty_subdomains: list[str] = field(default_factory=list)
    crowded_subdomains: list[tuple[str, int, float]] = field(default_factory=list)
    top_tags: list[tuple[str, int]] = field(default_factory=list)
    potential_duplicate_tags: list[tuple[str, str]] = field(default_factory=list)


def sample_article_text(markdown: str, max_chars: int = 2800) -> str:
    """Head + Middle + Tail smart sampling to preserve thesis, evidence, and conclusion within a token budget."""
    text = (markdown or "").strip()
    if len(text) <= max_chars:
        return text

    head_len = int(max_chars * 0.65)
    mid_len = int(max_chars * 0.20)
    tail_len = max_chars - head_len - mid_len

    mid_start = max(head_len, (len(text) - mid_len) // 2)
    head = text[:head_len].rstrip()
    middle = text[mid_start : mid_start + mid_len].strip()
    tail = text[-tail_len:].lstrip()
    return f"{head}\n\n[... 中间段落已按采样策略省略 ...]\n\n{middle}\n\n[... 后文已按采样策略省略 ...]\n\n{tail}"


def _parse_enum_safe(enum_cls: type[ContentType] | type[ReadingDepth], raw: Any, default: Any) -> Any:
    val = str(raw or "").strip()
    for member in enum_cls:
        if member.value == val or member.name.lower() == val.lower():
            return member
    return default


def _build_taxonomy_prompt_reference(taxonomy: TaxonomySchema) -> str:
    """Render compact, token-efficient reference of the locked 2-level tree and canonical tags."""
    lines: list[str] = []
    for d in taxonomy.domains:
        lines.append(f"- Domain `{d.id}` ({d.name}): {d.description}")
        for sub in d.subdomains:
            tags_preview = ", ".join(sub.canonical_tags[:14])
            lines.append(f"  - Subdomain `{sub.id}` ({sub.name}) | 常用标准标签: [{tags_preview}]")
    return "\n".join(lines)


class TaxonomyEngine:
    """Orchestrates two-stage controlled taxonomy bootstrap, closed-set classification, and governance."""

    def __init__(
        self,
        settings: Settings,
        resource_store: ResourceStore,
        topic_store: TopicStore,
        ai_client: DeepSeekClient | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self.settings = settings
        self.resource_store = resource_store
        self.topic_store = topic_store
        self.ai_client = ai_client or DeepSeekClient(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            default_model=settings.deepseek_model,
        )
        self.on_progress = on_progress

    def _emit(self, msg: str) -> None:
        if self.on_progress:
            self.on_progress(msg)

    # ------------------------------------------------------------------
    # Stage 1: Corpus-aware Taxonomy Bootstrap (Map-Reduce)
    # ------------------------------------------------------------------

    async def bootstrap_taxonomy(
        self,
        *,
        sample_limit: int | None = None,
        chunk_size: int = 240,
    ) -> tuple[TaxonomySchema, int, int]:
        """Analyze archived articles via Map-Reduce to synthesize a personal controlled taxonomy.

        Returns `(taxonomy_schema, total_prompt_tokens, total_completion_tokens)`.
        """
        col_names = {
            cid: c.title for cid, c in self.resource_store.registry.collections.items()
        }
        all_entries = list(self.resource_store.registry.articles.values())
        if sample_limit is not None and sample_limit > 0:
            all_entries = all_entries[:sample_limit]
        if not all_entries:
            raise ValueError("本地 `resource/` 尚无归档文章，请先运行 `zhihu sync`。")

        # Build compact corpus summaries: "[收藏夹] 标题 | 前100字摘要"
        corpus_lines: list[str] = []
        for entry in all_entries:
            art = self.resource_store.get_article(entry.uid)
            c_labels = "/".join(col_names.get(cid, cid) for cid in entry.collections) or "未分组"
            snippet = ""
            if art and art.content_markdown:
                snippet = " ".join(art.content_markdown.split())[:100]
            corpus_lines.append(f"[{c_labels}] {entry.title} | {snippet}")

        chunks = [corpus_lines[i : i + chunk_size] for i in range(0, len(corpus_lines), chunk_size)]
        self._emit(f"阶段 1（冷启动建表）：共 {len(corpus_lines)} 篇文章，分为 {len(chunks)} 个批次提炼主题分布...")

        total_in = 0
        total_out = 0
        chunk_summaries: list[dict[str, Any]] = []

        for idx, chunk in enumerate(chunks, start=1):
            self._emit(f"  正在分析第 {idx}/{len(chunks)} 批语料（{len(chunk)} 篇）...")
            res = await self.ai_client.complete_json(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "你是一位精通图书分类学与互联网信息架构的知识管理专家。"
                            "请分析这批知乎收藏文章的标题与摘要，归纳出其中反复出现的知识主题簇、大致篇数占比和高频规范概念词。"
                            "严格输出 JSON 对象：{\"clusters\": [{\"theme\": \"...\", \"subthemes\": [\"...\"], \"example_tags\": [\"...\"], \"approx_count\": 10}]}"
                        ),
                    },
                    {
                        "role": "user",
                        "content": "以下是本批次知乎收藏文章列表：\n" + "\n".join(chunk),
                    },
                ],
                temperature=0.2,
                max_tokens=2048,
            )
            total_in += res.prompt_tokens
            total_out += res.completion_tokens
            if res.parsed_json:
                chunk_summaries.append(res.parsed_json)

        self._emit("  正在综合所有批次结果，生成受控两级领域树与标准标签词表...")
        synth = await self.ai_client.complete_json(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是一位精通中图法/杜威十进制分类法、阮冈纳赞分面分类法与现代内容平台标签治理的资深信息架构师。\n"
                        "请根据用户知乎收藏库各批次的主题统计，设计一份【受控、互斥、稳定、防膨胀】的个人专属两级分类体系 `taxonomy`。\n"
                        "设计硬性约束：\n"
                        "1. 一级领域 `domains` 严格控制在 8~12 个，彼此互斥且覆盖用户全部收藏分布（含合理兜底）。\n"
                        "2. 每个一级领域下设 3~6 个二级子类 `subdomains`，总数控制在 35~60 个以内。\n"
                        "3. `id` 必须使用简短英文 kebab-case（如 `ai-ml`、`llm-agent`），`name` 使用精炼中文。\n"
                        "4. 每个二级子类预置 4~8 个高信息密度、规范统一的 `canonical_tags`（避免同义词和过于细碎的一次性词）。\n"
                        "5. 提供 `synonyms` 映射表（常见同义词/缩写 -> 标准 canonical_tag，至少 20 条）。\n"
                        "请严格输出 JSON：\n"
                        "{\n"
                        "  \"domains\": [\n"
                        "    {\n"
                        "      \"id\": \"ai-ml\",\n"
                        "      \"name\": \"人工智能与机器学习\",\n"
                        "      \"description\": \"一句话范围说明\",\n"
                        "      \"subdomains\": [\n"
                        "        {\"id\": \"llm-agent\", \"name\": \"大模型与 Agent\", \"description\": \"...\", \"canonical_tags\": [\"LLM\", \"Agent\"]}\n"
                        "      ]\n"
                        "    }\n"
                        "  ],\n"
                        "  \"synonyms\": {\"大语言模型\": \"LLM\", \"大模型\": \"LLM\"}\n"
                        "}"
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"用户收藏夹名称：{list(col_names.values())}\n"
                        f"各批次语料主题分布汇总：\n{json.dumps(chunk_summaries, ensure_ascii=False)}"
                    ),
                },
            ],
            temperature=0.2,
            max_tokens=4096,
        )
        total_in += synth.prompt_tokens
        total_out += synth.completion_tokens

        raw_json = synth.parsed_json or {}
        domains: list[DomainSpec] = []
        for d in raw_json.get("domains") or []:
            if not isinstance(d, dict) or not d.get("id") or not d.get("name"):
                continue
            subs: list[SubdomainSpec] = []
            for s in d.get("subdomains") or []:
                if not isinstance(s, dict) or not s.get("id") or not s.get("name"):
                    continue
                subs.append(
                    SubdomainSpec(
                        id=str(s["id"]).strip(),
                        name=str(s["name"]).strip(),
                        description=str(s.get("description") or "").strip(),
                        canonical_tags=[str(t).strip() for t in (s.get("canonical_tags") or []) if str(t).strip()],
                    )
                )
            if subs:
                domains.append(
                    DomainSpec(
                        id=str(d["id"]).strip(),
                        name=str(d["name"]).strip(),
                        description=str(d.get("description") or "").strip(),
                        subdomains=subs,
                    )
                )

        if not domains:
            raise ValueError("冷启动未能生成有效的分类领域树，请重试或使用 `zhihu topic init-default`。")

        synonyms = {
            str(k).strip(): str(v).strip()
            for k, v in (raw_json.get("synonyms") or {}).items()
            if str(k).strip() and str(v).strip()
        }

        taxonomy = TaxonomySchema(
            locked=True,
            min_cluster_size=self.settings.taxonomy_min_cluster_size,
            source="bootstrap",
            domains=domains,
            synonyms=synonyms,
        )
        self.topic_store.save_taxonomy(taxonomy)
        self._emit(
            f"冷启动建表完成：{len(domains)} 个一级领域，"
            f"{sum(len(d.subdomains) for d in domains)} 个二级子类，"
            f"{len(taxonomy.all_canonical_tags_map())} 个标准标签。"
        )
        return taxonomy, total_in, total_out

    # ------------------------------------------------------------------
    # Stage 2: Incremental Closed-Set Classification
    # ------------------------------------------------------------------

    async def classify_articles(
        self,
        *,
        uids: list[str] | None = None,
        limit: int | None = None,
        force: bool = False,
        concurrency: int | None = None,
    ) -> ClassificationRunReport:
        """Classify unclassified archived articles against the locked `taxonomy.json`."""
        taxonomy = self.topic_store.load_taxonomy()
        if taxonomy is None:
            raise ValueError(
                "尚未生成受控分类树 `zhihu/topic/taxonomy.json`。"
                "请先运行 `zhihu topic bootstrap`（基于你的收藏自动建表）或 `zhihu topic init-default`（使用预设词表）。"
            )

        article_index = self.topic_store.load_article_index()
        col_names = {cid: c.title for cid, c in self.resource_store.registry.collections.items()}

        target_uids = uids if uids is not None else list(self.resource_store.registry.articles.keys())
        report = ClassificationRunReport()
        pending_uids: list[str] = []

        for uid in target_uids:
            if not force and uid in article_index.articles:
                report.skipped_existing += 1
                continue
            pending_uids.append(uid)

        if limit is not None and limit > 0:
            pending_uids = pending_uids[:limit]
        report.total_candidates = len(pending_uids)

        if not pending_uids:
            self._emit("没有需要新分类的文章，跳过 AI 调用。")
            self.topic_store.rebuild_index_tables(taxonomy, article_index)
            return report

        taxonomy_ref = _build_taxonomy_prompt_reference(taxonomy)
        worker_count = max(1, concurrency or self.settings.taxonomy_concurrency)
        sem = asyncio.Semaphore(worker_count)
        state_lock = asyncio.Lock()
        done_counter = 0

        async def _classify_one(uid: str) -> None:
            nonlocal done_counter
            article = self.resource_store.get_article(uid)
            if article is None:
                return
            reg_entry = self.resource_store.registry.articles.get(uid)
            origin_cols = [col_names.get(cid, cid) for cid in (reg_entry.collections if reg_entry else [])]

            async with sem:
                try:
                    cls_result, promoted_local = await self._call_and_validate_one(
                        article=article,
                        origin_collections=origin_cols,
                        taxonomy=taxonomy,
                        taxonomy_ref=taxonomy_ref,
                        state_lock=state_lock,
                    )
                    async with state_lock:
                        article_index.articles[uid] = cls_result
                        article_index.total_prompt_tokens += cls_result.prompt_tokens
                        article_index.total_completion_tokens += cls_result.completion_tokens
                        report.classified_now += 1
                        report.prompt_tokens += cls_result.prompt_tokens
                        report.completion_tokens += cls_result.completion_tokens
                        for ptag in promoted_local:
                            if ptag not in report.promoted_tags:
                                report.promoted_tags.append(ptag)
                        done_counter += 1
                        # Checkpoint durably every article so Ctrl+C loses zero progress
                        self.topic_store.save_article_index(article_index)
                        self.topic_store.save_taxonomy(taxonomy)
                        self._emit(
                            f"  [{done_counter}/{report.total_candidates}] {article.title[:34]} "
                            f"-> {cls_result.primary_domain_name}/{cls_result.primary_subdomain_name} "
                            f"{cls_result.tags}"
                        )
                except Exception as exc:  # noqa: BLE001
                    async with state_lock:
                        report.failed_count += 1
                        report.errors.append((uid, str(exc)))
                        done_counter += 1
                        self._emit(f"  [{done_counter}/{report.total_candidates}] 分类失败 {uid}：{exc}")

        try:
            await asyncio.gather(*[_classify_one(uid) for uid in pending_uids])
        finally:
            self.topic_store.save_article_index(article_index)
            self.topic_store.save_taxonomy(taxonomy)
            self.topic_store.rebuild_index_tables(taxonomy, article_index)

        return report

    async def _call_and_validate_one(
        self,
        *,
        article: ArticleRecord,
        origin_collections: list[str],
        taxonomy: TaxonomySchema,
        taxonomy_ref: str,
        state_lock: asyncio.Lock,
    ) -> tuple[ArticleClassification, list[str]]:
        sampled = sample_article_text(
            article.content_markdown or article.excerpt or article.title,
            max_chars=self.settings.taxonomy_max_chars_per_article,
        )
        system_prompt = (
            "你是严谨的知识库受控分类引擎。请严格按照给定的【受控两级领域树】和【三层分面规范】对文章归类。\n"
            "硬性规则：\n"
            "1. primary_domain_id 与 primary_subdomain_id 必须严格选自下方列表，严禁自造新领域 ID。\n"
            "2. 仅当文章确实横跨两个学科时才填写 secondary_domain_id / secondary_subdomain_id，否则设为 null。\n"
            "3. tags（2~4 个）必须优先复用下方已有的标准标签；若文章确有重要新概念不在标准标签中，可最多提议 1 个精炼新词放入 proposed_new_tags，否则为空数组。\n"
            "4. content_type 必须严格从以下枚举选择：原理科普 | 实操指南 | 深度长评 | 经验复盘 | 案例拆解 | 观点洞察 | 书单资源。\n"
            "5. depth 必须严格从以下枚举选择：入门概览 | 进阶专题 | 硬核深度。\n"
            "6. one_liner：用 1 句高信息密度中文概括核心结论（<= 60 字）。\n"
            "7. memory_hooks：提炼 3~5 个最容易让人事后回忆起本文的具体线索（文中人物、经典案例、比喻、专有名词、标志性观点）。\n\n"
            f"【受控两级领域树与标准标签】\n{taxonomy_ref}\n\n"
            "严格返回 JSON 对象：\n"
            "{\n"
            "  \"primary_domain_id\": \"...\",\n"
            "  \"primary_subdomain_id\": \"...\",\n"
            "  \"secondary_domain_id\": null,\n"
            "  \"secondary_subdomain_id\": null,\n"
            "  \"tags\": [\"标签1\", \"标签2\"],\n"
            "  \"proposed_new_tags\": [],\n"
            "  \"content_type\": \"原理科普\",\n"
            "  \"depth\": \"进阶专题\",\n"
            "  \"one_liner\": \"...\",\n"
            "  \"memory_hooks\": [\"线索1\", \"线索2\", \"线索3\"]\n"
            "}"
        )
        user_prompt = (
            f"标题：{article.title}\n"
            f"作者：{article.author.name}\n"
            f"原知乎收藏夹：{', '.join(origin_collections) or '无'}\n"
            f"类型：{article.article_type.value}\n\n"
            f"正文内容（长文已按头中尾采样）：\n{sampled}"
        )

        res = await self.ai_client.complete_json(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.1,
            max_tokens=700,
        )
        data = res.parsed_json or {}

        # Strict closed-set primary domain validation
        primary_pair = taxonomy.find_by_name_or_id(
            str(data.get("primary_domain_id") or ""),
            str(data.get("primary_subdomain_id") or ""),
        )
        if primary_pair is None:
            # Deterministic fallback to first domain/subdomain rather than inventing an invalid ID
            first_d = taxonomy.domains[0]
            primary_pair = (first_d, first_d.subdomains[0])
        p_domain, p_sub = primary_pair

        # Optional secondary domain validation
        s_domain_id: str | None = None
        s_domain_name: str | None = None
        s_sub_id: str | None = None
        s_sub_name: str | None = None
        if data.get("secondary_domain_id") or data.get("secondary_subdomain_id"):
            sec_pair = taxonomy.find_by_name_or_id(
                str(data.get("secondary_domain_id") or ""),
                str(data.get("secondary_subdomain_id") or ""),
            )
            if sec_pair is not None and (sec_pair[0].id, sec_pair[1].id) != (p_domain.id, p_sub.id):
                s_domain_id, s_domain_name = sec_pair[0].id, sec_pair[0].name
                s_sub_id, s_sub_name = sec_pair[1].id, sec_pair[1].name

        # Controlled tag validation + synonym folding + candidate quarantine promotion
        raw_tags = [str(t).strip() for t in (data.get("tags") or []) if str(t).strip()]
        raw_proposed = [str(t).strip() for t in (data.get("proposed_new_tags") or []) if str(t).strip()]

        accepted_tags: list[str] = []
        staged_candidates: list[str] = []
        promoted_now: list[str] = []

        async with state_lock:
            canonical_map = taxonomy.all_canonical_tags_map()

            def _route_tag(raw: str, *, allow_quarantine: bool) -> None:
                norm = taxonomy.normalize_tag(raw)
                if not norm:
                    return
                key = norm.lower()
                if key in canonical_map:
                    canon = canonical_map[key]
                    if canon not in accepted_tags and len(accepted_tags) < 4:
                        accepted_tags.append(canon)
                    return
                if not allow_quarantine:
                    return
                # Quarantine into candidate pool; promote only once hit_count >= min_cluster_size
                cand_state = taxonomy.candidate_tags.get(key)
                if cand_state is None:
                    cand_state = CandidateTagState(
                        tag=norm,
                        hit_count=0,
                        article_uids=[],
                        suggested_domain_id=p_domain.id,
                        suggested_subdomain_id=p_sub.id,
                    )
                    taxonomy.candidate_tags[key] = cand_state
                if article.uid not in cand_state.article_uids:
                    cand_state.article_uids.append(article.uid)
                    cand_state.hit_count = len(cand_state.article_uids)

                if cand_state.hit_count >= taxonomy.min_cluster_size:
                    # Promote to canonical tag under its primary subdomain!
                    target_pair = taxonomy.get_subdomain(
                        cand_state.suggested_domain_id or p_domain.id,
                        cand_state.suggested_subdomain_id or p_sub.id,
                    )
                    target_sub = target_pair[1] if target_pair else p_sub
                    if cand_state.tag not in target_sub.canonical_tags:
                        target_sub.canonical_tags.append(cand_state.tag)
                    canonical_map[key] = cand_state.tag
                    del taxonomy.candidate_tags[key]
                    promoted_now.append(cand_state.tag)
                    if cand_state.tag not in accepted_tags and len(accepted_tags) < 4:
                        accepted_tags.append(cand_state.tag)
                else:
                    if cand_state.tag not in staged_candidates:
                        staged_candidates.append(cand_state.tag)

            for t in raw_tags:
                _route_tag(t, allow_quarantine=True)
            for t in raw_proposed[:2]:
                _route_tag(t, allow_quarantine=True)

            # Guarantee every article gets at least 1 canonical tag from its subdomain if none matched
            if not accepted_tags and p_sub.canonical_tags:
                accepted_tags.append(p_sub.canonical_tags[0])

        content_type = _parse_enum_safe(ContentType, data.get("content_type"), ContentType.OPINION)
        depth = _parse_enum_safe(ReadingDepth, data.get("depth"), ReadingDepth.INTERMEDIATE)
        one_liner = str(data.get("one_liner") or "").strip()[:120]
        hooks = [str(h).strip() for h in (data.get("memory_hooks") or []) if str(h).strip()][:6]

        classification = ArticleClassification(
            uid=article.uid,
            title=article.title,
            author=article.author.name,
            article_type=article.article_type,
            source_url=article.source_url,
            resource_json=f"../resource/_articles/{article.uid}/article.json",
            resource_md=f"../resource/_articles/{article.uid}/article.md",
            primary_domain_id=p_domain.id,
            primary_domain_name=p_domain.name,
            primary_subdomain_id=p_sub.id,
            primary_subdomain_name=p_sub.name,
            secondary_domain_id=s_domain_id,
            secondary_domain_name=s_domain_name,
            secondary_subdomain_id=s_sub_id,
            secondary_subdomain_name=s_sub_name,
            tags=accepted_tags,
            candidate_tags=staged_candidates,
            content_type=content_type,
            depth=depth,
            one_liner=one_liner,
            memory_hooks=hooks,
            model=res.model,
            prompt_tokens=res.prompt_tokens,
            completion_tokens=res.completion_tokens,
        )
        return classification, promoted_now

    # ------------------------------------------------------------------
    # Taxonomy Governance & Audit (`zhihu topic audit / merge-tag`)
    # ------------------------------------------------------------------

    def audit_taxonomy(self) -> TaxonomyAuditReport:
        taxonomy = self.topic_store.load_taxonomy()
        article_index = self.topic_store.load_article_index()
        total_archive = len(self.resource_store.registry.articles)
        classified_count = len(article_index.articles)

        report = TaxonomyAuditReport(
            total_archive_articles=total_archive,
            classified_articles=classified_count,
            unclassified_articles=max(0, total_archive - classified_count),
        )
        if taxonomy is None:
            return report

        report.total_domains = len(taxonomy.domains)
        report.total_subdomains = sum(len(d.subdomains) for d in taxonomy.domains)
        canon_map = taxonomy.all_canonical_tags_map()
        report.total_canonical_tags = len(canon_map)
        report.candidate_pool_size = len(taxonomy.candidate_tags)

        sub_counter: Counter[str] = Counter()
        tag_counter: Counter[str] = Counter()
        for cls in article_index.articles.values():
            sub_counter[f"{cls.primary_domain_name}/{cls.primary_subdomain_name}"] += 1
            for tag in cls.tags:
                tag_counter[tag] += 1

        for d in taxonomy.domains:
            for s in d.subdomains:
                label = f"{d.name}/{s.name}"
                cnt = sub_counter.get(label, 0)
                if cnt == 0:
                    report.empty_subdomains.append(label)
                elif classified_count >= 20 and (cnt / classified_count) > 0.22:
                    report.crowded_subdomains.append((label, cnt, round(cnt / classified_count * 100, 1)))

        near = [
            (cand.tag, cand.hit_count)
            for cand in taxonomy.candidate_tags.values()
            if cand.hit_count >= max(1, taxonomy.min_cluster_size - 1)
        ]
        near.sort(key=lambda x: (-x[1], x[0]))
        report.near_promotion_tags = near[:15]
        report.top_tags = tag_counter.most_common(15)

        # Heuristic near-duplicate check among canonical tags
        canon_list = sorted(canon_map.values(), key=len)
        seen_pairs: set[tuple[str, str]] = set()
        for i, a in enumerate(canon_list):
            for b in canon_list[i + 1 :]:
                if len(a) >= 2 and a.lower() in b.lower() and a.lower() != b.lower():
                    pair = (a, b)
                    if pair not in seen_pairs:
                        seen_pairs.add(pair)
                        report.potential_duplicate_tags.append(pair)
                        if len(report.potential_duplicate_tags) >= 10:
                            break
            if len(report.potential_duplicate_tags) >= 10:
                break

        return report

    def merge_tags(self, source_tag: str, target_tag: str) -> int:
        """Fold `source_tag` into `target_tag` across synonyms, taxonomy, and classified articles."""
        taxonomy = self.topic_store.load_taxonomy()
        if taxonomy is None:
            raise ValueError("尚未初始化 `taxonomy.json`。")
        src = source_tag.strip()
        dst = target_tag.strip()
        if not src or not dst or src.lower() == dst.lower():
            raise ValueError("源标签与目标标签不能为空且不能相同。")

        taxonomy.synonyms[src] = dst
        for d in taxonomy.domains:
            for s in d.subdomains:
                s.canonical_tags = [t for t in s.canonical_tags if t.lower() != src.lower()]
        taxonomy.candidate_tags.pop(src.lower(), None)

        article_index = self.topic_store.load_article_index()
        updated = 0
        for cls in article_index.articles.values():
            changed = False
            new_tags: list[str] = []
            for t in cls.tags:
                mapped = dst if t.lower() == src.lower() else t
                if mapped != t:
                    changed = True
                if mapped not in new_tags:
                    new_tags.append(mapped)
            if changed:
                cls.tags = new_tags
                updated += 1

        self.topic_store.save_taxonomy(taxonomy)
        self.topic_store.save_article_index(article_index)
        self.topic_store.rebuild_index_tables(taxonomy, article_index)
        return updated
