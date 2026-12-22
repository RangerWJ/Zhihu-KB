"""Command-line interface for `zhihu-kb` (Sync, Controlled Taxonomy, Search Index, Local Reader)."""

from __future__ import annotations

import asyncio
import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from zhihu_kb import __version__
from zhihu_kb.ai.deepseek_client import DeepSeekApiError, DeepSeekConfigError
from zhihu_kb.config import load_settings
from zhihu_kb.models.article import ArticleRecord, AssetFailureCategory
from zhihu_kb.scraper.browser import ZhihuBrowserSession, resolve_browser_channel
from zhihu_kb.scraper.sync_engine import SyncEngine
from zhihu_kb.scraper.zhihu_client import (
    PlaywrightZhihuClient,
    ZhihuApiError,
    ZhihuAuthError,
    ZhihuRiskControlError,
)
from zhihu_kb.server.app import create_app
from zhihu_kb.storage.resource_store import ResourceStore
from zhihu_kb.storage.search_index import SearchIndex
from zhihu_kb.taxonomy.default_taxonomy import build_default_taxonomy
from zhihu_kb.taxonomy.engine import TaxonomyEngine
from zhihu_kb.taxonomy.store import TopicStore

app = typer.Typer(
    name="zhihu",
    help="知乎个人本地知识库工具（100% 本地存储 · 增量同步 · AI 受控分类 · Google 风格阅读器）",
    no_args_is_help=True,
)
topic_app = typer.Typer(
    name="topic",
    help="受控三层分面再分类引擎（DeepSeek 建表、增量分类、标签治理与 `zhihu/topic/` 索引）",
    no_args_is_help=True,
)
app.add_typer(topic_app, name="topic")

console = Console()

_CATEGORY_LABELS: dict[AssetFailureCategory, str] = {
    AssetFailureCategory.UPSTREAM_PLACEHOLDER: "[dim]源站无效空占位符（客观无图）[/dim]",
    AssetFailureCategory.UPSTREAM_NOT_FOUND: "[yellow]源站图床 404/失效（客观图片失效）[/yellow]",
    AssetFailureCategory.UPSTREAM_FORBIDDEN: "[red]图床拒绝访问 403（需排查）[/red]",
    AssetFailureCategory.NETWORK_OR_TRANSIENT: "[magenta]网络/临时错误（可重试）[/magenta]",
    AssetFailureCategory.UNKNOWN: "[red]未知原因（可重试）[/red]",
}


def _resolve_root(root: Path | None) -> Path | None:
    return root.resolve() if root is not None else None


def _render_asset_failures_table(articles: list[ArticleRecord], title: str = "图片未下载原因明细") -> None:
    if not articles:
        return

    table = Table(title=title, show_lines=True)
    table.add_column("文章 UID / 标题", style="cyan", max_width=38)
    table.add_column("归因分类", max_width=24)
    table.add_column("可重试", justify="center", width=8)
    table.add_column("诊断说明与链接", max_width=58)

    has_rows = False
    for art in articles:
        short_title = art.title if len(art.title) <= 28 else art.title[:28] + "…"
        art_label = f"{art.uid}\n{short_title}"
        if art.asset_failures:
            for rec in art.asset_failures:
                has_rows = True
                cat_label = _CATEGORY_LABELS.get(rec.category, rec.category.value)
                retry_label = "[green]是[/green]" if rec.retryable else "[dim]否[/dim]"
                detail = f"{rec.reason}\n[dim]{rec.url}[/dim]"
                table.add_row(art_label, cat_label, retry_label, detail)
        elif art.failed_assets:
            for url in art.failed_assets:
                has_rows = True
                table.add_row(
                    art_label,
                    "[yellow]旧版记录（待诊断）[/yellow]",
                    "[green]是[/green]",
                    f"运行 `zhihu repair-assets` 以尝试多候选回退并生成精确归因\n[dim]{url}[/dim]",
                )

    if has_rows:
        console.print()
        console.print(table)


# ------------------------------------------------------------------
# Core & Milestone 1 commands
# ------------------------------------------------------------------


@app.command()
def version() -> None:
    """显示当前版本与目录信息。"""
    settings = load_settings()
    channel = resolve_browser_channel(settings.zhihu_browser_channel) or "playwright-chromium"
    console.print(f"zhihu-kb v{__version__}")
    console.print(f"工作根目录：{settings.project_root}")
    console.print(f"知识库目录：{settings.resource_dir}")
    console.print(f"分类索引目录：{settings.topic_dir}")
    console.print(f"阅读器目录：{settings.render_dir}")
    console.print(f"浏览器通道：{channel}")


@app.command()
def login(
    timeout: Annotated[int, typer.Option(help="等待手动扫码/登录的最长秒数")] = 300,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """打开本地浏览器完成知乎登录，并将登录态仅保存在本地 `.auth/` 目录。"""
    settings = load_settings(_resolve_root(root))
    channel = resolve_browser_channel(settings.zhihu_browser_channel) or "playwright-chromium"
    console.print(
        Panel.fit(
            f"即将启动本地浏览器（通道：{channel}）打开知乎登录页。\n"
            "请在弹出窗口中自行扫码或手机号登录，本脚本不读取也不保存你的密码。\n"
            f"登录态仅保存在本地：{settings.browser_profile_dir}",
            title="知乎本地登录",
            border_style="blue",
        )
    )

    async def _run() -> None:
        async with ZhihuBrowserSession(settings, headless=False) as session:
            account = await session.interactive_login(timeout_seconds=timeout)
            console.print(
                f"[green]登录成功！[/green] 当前账号：[bold]{account.name}[/bold] (@{account.url_token})"
            )

    try:
        asyncio.run(_run())
    except TimeoutError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    except Exception as exc:  # noqa: BLE001
        console.print(f"[red]登录过程发生错误：{exc}[/red]")
        raise typer.Exit(code=1) from exc


@app.command()
def whoami(
    headless: Annotated[bool, typer.Option(help="是否以无头模式验证登录态")] = True,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """检查本地保存的知乎登录态是否仍然有效。"""
    settings = load_settings(_resolve_root(root))

    async def _run() -> None:
        async with ZhihuBrowserSession(settings, headless=headless) as session:
            account = await session.verify_login()
            if account is None:
                console.print("[yellow]当前未登录或登录态已过期，请运行 `zhihu login`。[/yellow]")
                raise typer.Exit(code=1)
            console.print(
                f"[green]登录态有效：[/green][bold]{account.name}[/bold] (@{account.url_token})"
            )

    asyncio.run(_run())


@app.command()
def sync(
    collection_id: Annotated[
        list[str] | None,
        typer.Option("--collection-id", "-c", help="仅同步指定收藏夹 ID（可多次传入）"),
    ] = None,
    include_following: Annotated[
        bool,
        typer.Option("--include-following", help="是否同时同步“我关注的收藏夹”"),
    ] = False,
    force_full: Annotated[
        bool,
        typer.Option("--force-full", help="忽略早停，从头扫描一次全部收藏夹（仍不重复下载已有文章）"),
    ] = False,
    headless: Annotated[
        bool | None,
        typer.Option("--headless/--no-headless", help="覆盖 .env 中的无头浏览器设置"),
    ] = None,
    download_images: Annotated[
        bool | None,
        typer.Option("--images/--no-images", help="是否自动将文章图片下载到本地"),
    ] = None,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """增量同步知乎收藏夹到本地 `resource/`（首次支持断点续传，后续自动早停，只增不删）。"""
    settings = load_settings(_resolve_root(root))
    if download_images is not None:
        settings.zhihu_download_images = download_images
    effective_headless = settings.zhihu_headless if headless is None else headless

    store = ResourceStore(settings.resource_dir)

    async def _run() -> None:
        async with ZhihuBrowserSession(settings, headless=effective_headless) as session:
            client = PlaywrightZhihuClient(
                session.page,
                delay_min=settings.zhihu_request_delay_min,
                delay_max=settings.zhihu_request_delay_max,
            )
            engine = SyncEngine(
                settings=settings,
                store=store,
                client=client,
                on_progress=lambda msg: console.print(msg),
            )
            summary = await engine.sync_all(
                collection_ids=collection_id,
                include_following=include_following,
                force_full=force_full,
            )

        table = Table(title="本次同步汇总", show_lines=False)
        table.add_column("收藏夹", style="cyan")
        table.add_column("模式")
        table.add_column("新增归档", justify="right", style="green")
        table.add_column("复用已有", justify="right")
        table.add_column("图片(成/败)", justify="right")
        table.add_column("状态")

        for rep in summary.collections_synced:
            status_text = rep.status
            if rep.stopped_early:
                status_text += " (早停)"
            table.add_row(
                rep.title,
                rep.mode,
                str(rep.new_articles_downloaded),
                str(rep.reused_existing_articles),
                f"{rep.images_downloaded}/{rep.images_failed}",
                status_text,
            )

        console.print()
        console.print(table)
        console.print(
            f"总计：新增归档 [bold green]{summary.total_new_articles}[/bold green] 篇，"
            f"复用已有 [bold]{summary.total_reused_articles}[/bold] 篇，"
            f"图片下载成功 {summary.total_images_downloaded} / 失败 {summary.total_images_failed}。"
        )
        if summary.total_new_articles > 0:
            topic_store = TopicStore(settings.topic_dir)
            idx = SearchIndex(settings.search_db_path)
            indexed = idx.rebuild(store, topic_store)
            console.print(f"[dim]已同步刷新本地全文检索索引（共 {indexed} 篇）。[/dim]")
        if summary.total_images_failed > 0:
            console.print(
                "[dim]提示：可运行 `zhihu status --show-failures` 查看精确失败归因，"
                "或运行 `zhihu repair-assets` 补齐可重试图片。[/dim]"
            )
        if summary.risk_blocked:
            console.print(
                "[yellow]提示：因知乎触发安全验证或限流已安全暂停，已保存所有断点，稍后再次执行 `zhihu sync` 即可续传。[/yellow]"
            )

    try:
        asyncio.run(_run())
    except ZhihuAuthError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    except (ZhihuRiskControlError, ZhihuApiError) as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=2) from exc


@app.command("repair-assets")
def repair_assets(
    force: Annotated[
        bool,
        typer.Option("--force", help="强制重新探测已被标记为客观失效(404/空占位符)的图片"),
    ] = False,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """重新解析原 HTML 候选链接并补齐失败图片，同时输出结构化失败归因诊断。"""
    settings = load_settings(_resolve_root(root))
    store = ResourceStore(settings.resource_dir)

    async def _run() -> None:
        engine = SyncEngine(settings=settings, store=store, client=None)  # type: ignore[arg-type]
        report = await engine.repair_failed_assets(include_permanent=force)

        console.print(
            Panel.fit(
                f"检查文章数：{report.articles_checked} 篇\n"
                f"本次成功补齐：[bold green]{report.images_recovered}[/bold green] 张\n"
                f"剩余可重试失败：[bold magenta]{report.remaining_retryable}[/bold magenta] 张\n"
                f"源站客观失效/空占位符（不可下载）：[bold yellow]{report.remaining_permanent}[/bold yellow] 张",
                title="图片修复与归因汇总",
                border_style="green" if report.remaining_retryable == 0 else "yellow",
            )
        )

        remaining_articles = store.list_asset_failure_articles()
        _render_asset_failures_table(remaining_articles, title="剩余未下载图片的精确归因明细")

    asyncio.run(_run())


@app.command()
def status(
    show_failures: Annotated[
        bool,
        typer.Option("--show-failures", "-f", help="展示所有未下载图片的逐条归因明细"),
    ] = False,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """查看本地知识库统计、分类进度与图片健康度（无需联网）。"""
    settings = load_settings(_resolve_root(root))
    store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    stats = store.get_stats()
    cls_index = topic_store.load_article_index()
    has_tax = topic_store.has_taxonomy()

    console.print(
        Panel.fit(
            f"知识库目录：{settings.resource_dir}\n"
            f"已同步收藏夹：{stats['total_collections']} 个\n"
            f"全局唯一文章：{stats['total_unique_articles']} 篇（已 AI 再分类：{len(cls_index.articles)} 篇）\n"
            f"受控分类树：{('已建立 (`topic/taxonomy.json`)' if has_tax else '尚未建立（运行 `zhihu topic bootstrap` 或 `init-default`）')}\n"
            f"已本地化图片：{stats['total_localized_images']} 张\n"
            f"待重试修复图片：{stats['retryable_failed_assets']} 张（涉及 {stats['articles_with_retryable_assets']} 篇文章）\n"
            f"源站客观失效/空占位图：{stats['permanent_failed_assets']} 张（无需重试）",
            title="知乎本地知识库状态",
            border_style="cyan",
        )
    )

    if not stats["collections"]:
        console.print("[dim]尚无已同步的收藏夹，请先执行 `zhihu login` 与 `zhihu sync`。[/dim]")
        return

    table = Table(title="收藏夹明细")
    table.add_column("ID", style="dim")
    table.add_column("收藏夹名称", style="cyan")
    table.add_column("本地目录")
    table.add_column("本地/远端篇数", justify="right")
    table.add_column("同步进度")
    table.add_column("最近状态")

    has_remote_gap = False
    for col in stats["collections"]:
        if col.local_item_count < col.remote_item_count:
            has_remote_gap = True
        st = store.sync_state.collections.get(col.collection_id)
        progress = (
            "首次完成 (增量模式)"
            if (st and st.initial_sync_completed)
            else f"断点续传 (offset={st.resume_offset if st else 0})"
        )
        last_status = st.last_status if st else "never"
        table.add_row(
            col.collection_id,
            col.title,
            col.dir_name,
            f"{col.local_item_count} / {col.remote_item_count}",
            progress,
            last_status,
        )

    console.print(table)
    if has_remote_gap:
        console.print(
            "[dim]注：部分收藏夹“本地篇数”略小于“远端篇数”，通常是知乎原文章/回答已被作者删除或平台屏蔽"
            "（知乎收藏夹总数仍计入已失效条目，但接口不会返回正文）。[/dim]"
        )

    if show_failures:
        _render_asset_failures_table(store.list_asset_failure_articles())


# ------------------------------------------------------------------
# Milestone 2: Controlled 3-layer Taxonomy commands (`zhihu topic ...`)
# ------------------------------------------------------------------


@topic_app.command("init-default")
def topic_init_default(
    force: Annotated[bool, typer.Option("--force", help="覆盖已有的 `taxonomy.json`")] = False,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """零 Token 生成预设的 10 大领域受控分类树 `zhihu/topic/taxonomy.json`（可直接微调后用于分类）。"""
    settings = load_settings(_resolve_root(root))
    topic_store = TopicStore(settings.topic_dir)
    if topic_store.has_taxonomy() and not force:
        console.print(
            f"[yellow]已存在受控分类树：{topic_store.taxonomy_path}。如需覆盖请加 `--force`。[/yellow]"
        )
        raise typer.Exit(code=1)

    taxonomy = build_default_taxonomy(min_cluster_size=settings.taxonomy_min_cluster_size)
    topic_store.save_taxonomy(taxonomy)
    console.print(
        f"[green]已生成默认受控分类树：[/green]{topic_store.taxonomy_path}\n"
        f"共 {len(taxonomy.domains)} 个一级领域、"
        f"{sum(len(d.subdomains) for d in taxonomy.domains)} 个二级子类、"
        f"{len(taxonomy.all_canonical_tags_map())} 个标准标签、"
        f"{len(taxonomy.synonyms)} 条同义词映射。\n"
        "你可以直接编辑该 JSON 调整个人偏好，确认后执行 `zhihu topic classify` 开始增量归类。"
    )


@topic_app.command("bootstrap")
def topic_bootstrap(
    sample_limit: Annotated[int | None, typer.Option(help="最多抽样多少篇文章用于建表（默认全部）")] = None,
    chunk_size: Annotated[int, typer.Option(help="每批喂给 DeepSeek 的文章标题/摘要条数")] = 240,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """【阶段 1】调用 DeepSeek 扫描你的真实收藏分布，Map-Reduce 合成个人专属受控分类树 `taxonomy.json`。"""
    settings = load_settings(_resolve_root(root))
    resource_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    engine = TaxonomyEngine(settings, resource_store, topic_store, on_progress=lambda m: console.print(m))

    async def _run() -> None:
        taxonomy, in_tok, out_tok = await engine.bootstrap_taxonomy(
            sample_limit=sample_limit,
            chunk_size=chunk_size,
        )
        table = Table(title="已生成的个人专属受控分类树（topic/taxonomy.json）")
        table.add_column("一级领域", style="cyan")
        table.add_column("二级子类", style="green")
        table.add_column("标准标签数", justify="right")
        for d in taxonomy.domains:
            sub_names = " · ".join(s.name for s in d.subdomains)
            tag_cnt = sum(len(s.canonical_tags) for s in d.subdomains)
            table.add_row(f"{d.name} ({d.id})", sub_names, str(tag_cnt))
        console.print()
        console.print(table)
        console.print(
            f"Token 消耗：输入 {in_tok:,} / 输出 {out_tok:,}。"
            f"\n审阅微调 `{topic_store.taxonomy_path}` 后，运行 `zhihu topic classify` 开始闭集分类。"
        )

    try:
        asyncio.run(_run())
    except (DeepSeekConfigError, DeepSeekApiError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


@topic_app.command("classify")
def topic_classify(
    limit: Annotated[int | None, typer.Option("--limit", "-n", help="本次最多分类多少篇未分类文章（适合先小批量试跑）")] = None,
    force: Annotated[bool, typer.Option("--force", help="强制重新分类已分类的文章")] = False,
    concurrency: Annotated[int | None, typer.Option("--concurrency", "-j", help="并发请求数")] = None,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """【阶段 2】基于锁定的 `taxonomy.json` 对未分类文章做闭集增量分类，并产出 `zhihu/topic/` 轻量索引表。"""
    settings = load_settings(_resolve_root(root))
    resource_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    engine = TaxonomyEngine(settings, resource_store, topic_store, on_progress=lambda m: console.print(m))

    async def _run() -> None:
        report = await engine.classify_articles(
            limit=limit,
            force=force,
            concurrency=concurrency,
        )
        search_idx = SearchIndex(settings.search_db_path)
        indexed = search_idx.rebuild(resource_store, topic_store)

        console.print(
            Panel.fit(
                f"本次新分类：[bold green]{report.classified_now}[/bold green] 篇\n"
                f"跳过已分类：{report.skipped_existing} 篇\n"
                f"失败篇数：{report.failed_count} 篇\n"
                f"候补池自动晋升标签：{', '.join(report.promoted_tags) if report.promoted_tags else '无'}\n"
                f"Token 消耗：输入 {report.prompt_tokens:,} / 输出 {report.completion_tokens:,}\n"
                f"已同步更新 `zhihu/topic/` 轻量表与全文索引（{indexed} 篇）",
                title="AI 受控分类汇总",
                border_style="green" if report.failed_count == 0 else "yellow",
            )
        )

    try:
        asyncio.run(_run())
    except (DeepSeekConfigError, DeepSeekApiError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


@topic_app.command("audit")
def topic_audit(
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """标签治理体检：检查分类覆盖率、空/过载子类、准晋升候选标签与潜在重复标签。"""
    settings = load_settings(_resolve_root(root))
    resource_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    engine = TaxonomyEngine(settings, resource_store, topic_store)
    audit = engine.audit_taxonomy()

    console.print(
        Panel.fit(
            f"知识库总文章：{audit.total_archive_articles} 篇\n"
            f"已分类 / 未分类：[green]{audit.classified_articles}[/green] / [yellow]{audit.unclassified_articles}[/yellow] 篇\n"
            f"领域结构：{audit.total_domains} 个一级领域 · {audit.total_subdomains} 个二级子类\n"
            f"标准 Topic 标签：{audit.total_canonical_tags} 个 · 候选池隔离中：{audit.candidate_pool_size} 个",
            title="受控分类体系治理报告",
            border_style="cyan",
        )
    )
    if audit.top_tags:
        console.print("高频标签 TOP 15：" + "、".join(f"{t}({c})" for t, c in audit.top_tags))
    if audit.near_promotion_tags:
        console.print("接近晋升阈值的候选标签：" + "、".join(f"{t}({c}篇)" for t, c in audit.near_promotion_tags))
    if audit.crowded_subdomains:
        console.print(
            "[yellow]文章占比较高的子类（可考虑拆分）：[/yellow]"
            + "、".join(f"{name}({cnt}篇/{pct}%)" for name, cnt, pct in audit.crowded_subdomains)
        )
    if audit.potential_duplicate_tags:
        console.print(
            "[yellow]疑似近义/包含关系标签（可用 `zhihu topic merge-tag` 合并）：[/yellow]"
            + "、".join(f"{a} <-> {b}" for a, b in audit.potential_duplicate_tags)
        )


@topic_app.command("merge-tag")
def topic_merge_tag(
    source_tag: Annotated[str, typer.Argument(help="要被折叠合并的源标签")],
    target_tag: Annotated[str, typer.Argument(help="保留的目标标准标签")],
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """将重复或近义标签合并到目标标准标签，并写入同义词表防止复发。"""
    settings = load_settings(_resolve_root(root))
    resource_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    engine = TaxonomyEngine(settings, resource_store, topic_store)
    updated = engine.merge_tags(source_tag, target_tag)
    SearchIndex(settings.search_db_path).rebuild(resource_store, topic_store)
    console.print(
        f"[green]已将 `{source_tag}` 合并至 `{target_tag}`（写入同义词表，同步更新 {updated} 篇文章并重建索引）。[/green]"
    )


@topic_app.command("rebuild")
def topic_rebuild(
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """零 API 调用重建 `zhihu/topic/domains/`、`tags/` 轻量索引表与全文检索数据库。"""
    settings = load_settings(_resolve_root(root))
    resource_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    manifest = topic_store.rebuild_index_tables()
    indexed = SearchIndex(settings.search_db_path).rebuild(resource_store, topic_store)
    console.print(
        f"[green]重建完成：[/green]{len(manifest.domains)} 张领域表、{len(manifest.tags)} 张标签表，"
        f"SQLite FTS5 索引 {indexed} 篇文章。"
    )


# ------------------------------------------------------------------
# Milestone 3: Full-text index & Google M3 Reader server
# ------------------------------------------------------------------


@app.command("index")
def rebuild_index(
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """重建 SQLite FTS5 本地全文检索索引（`zhihu/data/search.db`）。"""
    settings = load_settings(_resolve_root(root))
    resource_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    idx = SearchIndex(settings.search_db_path)
    t0 = time.perf_counter()
    count = idx.rebuild(resource_store, topic_store)
    elapsed = time.perf_counter() - t0
    console.print(
        f"[green]全文检索索引构建完成：[/green]共索引 {count} 篇文章，耗时 {elapsed:.2f}s（{settings.search_db_path}）。"
    )


@app.command()
def serve(
    host: Annotated[str | None, typer.Option(help="监听地址（默认 127.0.0.1 仅本机可访问）")] = None,
    port: Annotated[int | None, typer.Option(help="监听端口（默认 8765）")] = None,
    no_browser: Annotated[bool, typer.Option("--no-browser", help="启动后不自动打开浏览器")] = False,
    root: Annotated[Path | None, typer.Option(help="自定义 zhihu 根目录")] = None,
) -> None:
    """启动 Google 风格本地知识库阅读器与单篇隔离 AI 伴读服务。"""
    settings = load_settings(_resolve_root(root))
    bind_host = host or settings.server_host
    bind_port = port or settings.server_port
    url = f"http://{bind_host}:{bind_port}"

    console.print(
        Panel.fit(
            f"本地阅读器地址：[bold blue]{url}[/bold blue]\n"
            f"知识库目录：{settings.resource_dir}\n"
            f"对话隔离目录：{settings.conversations_dir}\n"
            f"DeepSeek API：{'[green]已配置[/green]' if settings.deepseek_api_key else '[yellow]未配置（可在页面右上角设置中填写或写入 .env）[/yellow]'}",
            title="知乎本地知识库 · Google 风格阅读器",
            border_style="blue",
        )
    )

    if not no_browser:
        def _open_later() -> None:
            time.sleep(1.0)
            webbrowser.open(url)

        threading.Thread(target=_open_later, daemon=True).start()

    fastapi_app = create_app(settings)
    uvicorn.run(fastapi_app, host=bind_host, port=bind_port, log_level="info")
