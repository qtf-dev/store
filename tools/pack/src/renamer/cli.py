"""Command-line interface for Bulk Suffix Renamer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn
from rich.table import Table

from . import __version__
from .config import PackConfig, find_config_file, load_pack_config
from .core import (
    PackPlan,
    PlanItem,
    UnpackPlan,
    VerifyMode,
    execute_pack,
    execute_unpack,
    generate_pack_plan,
    generate_unpack_plan,
    verify_directory,
)
from .logger import setup_logger
from .manifest import (
    MANIFEST_FILENAME,
    PackManifest,
    discover_manifests,
    load_manifest,
    manifest_path_for,
)
from .registry import ProjectRecord, ProjectRegistry

DEFAULT_PREVIEW_LIMIT = 20

app = typer.Typer(
    name="renamer",
    help="Bulk Suffix Renamer - 面向源码跨机同步的批量后缀打包、解包与校验工具",
    add_completion=False,
    no_args_is_help=True,
)
console = Console()


class TargetType(str, Enum):
    file = "file"
    dir = "dir"
    both = "both"


class VerifyModeOption(str, Enum):
    packed = "packed"
    unpacked = "unpacked"


@dataclass(frozen=True)
class ProjectCandidate:
    """Selectable packed project candidate from directory discovery or local registry."""

    name: str
    packed_dir: Path
    suffix: str
    file_count: int
    updated_at: str
    origin: str
    source_dir: Optional[str] = None
    manifest: Optional[PackManifest] = None


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"bulk-suffix-renamer {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="显示版本号并退出",
    ),
) -> None:
    """批量后缀打包、项目记录、选择解包与完整性校验工具。"""


def _format_bytes(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def _render_plan_table(
    title: str,
    items: Sequence[PlanItem],
    left_header: str,
    right_header: str,
    is_unpack: bool,
    preview_limit: int,
    show_all: bool,
) -> None:
    """Render a compact preview table with optional truncation."""
    display_items = list(items)
    if not show_all:
        # Prioritize changed items (copy/delete) ahead of skipped items in preview
        changed = [item for item in display_items if item.action != "skip"]
        skipped = [item for item in display_items if item.action == "skip"]
        display_items = changed + skipped

    total = len(display_items)
    limit = total if (show_all or preview_limit <= 0) else min(preview_limit, total)

    table = Table(title=title, show_lines=False)
    table.add_column("操作", width=8)
    table.add_column(left_header, style="dim")
    table.add_column(right_header, style="cyan")

    action_style = {
        "copy": "[green]写入[/green]",
        "skip": "[dim]跳过[/dim]",
        "delete": "[red]清理[/red]",
    }

    for item in display_items[:limit]:
        if item.action == "delete":
            left = "-"
            right = item.source_rel if is_unpack else item.packed_rel
        elif is_unpack:
            left = item.packed_rel
            right = item.source_rel
        else:
            left = item.source_rel
            right = item.packed_rel
        table.add_row(action_style[item.action], left, right)

    console.print(table)
    if limit < total:
        console.print(
            f"[dim]... 其余 {total - limit} 条已折叠（传入 --verbose 或 --preview-limit 0 查看全部）[/dim]"
        )


def _render_candidates_table(candidates: Sequence[ProjectCandidate], title: str) -> None:
    table = Table(title=title, show_lines=False)
    table.add_column("#", justify="right", style="bold cyan", width=4)
    table.add_column("项目名", style="bold")
    table.add_column("后缀", style="magenta")
    table.add_column("文件数", justify="right")
    table.add_column("打包目录", style="dim")
    table.add_column("更新时间", style="dim")
    table.add_column("状态", justify="center")

    for idx, cand in enumerate(candidates, start=1):
        status = "[green]就绪[/green]" if cand.packed_dir.is_dir() else "[red]缺失[/red]"
        table.add_row(
            str(idx),
            cand.name,
            cand.suffix,
            str(cand.file_count),
            str(cand.packed_dir),
            cand.updated_at or "-",
            status,
        )

    console.print(table)


def _select_candidate(
    candidates: Sequence[ProjectCandidate],
    project_name: Optional[str],
    allow_all: bool = False,
) -> List[ProjectCandidate]:
    """Select one (or all) project candidate by name or interactive prompt."""
    if not candidates:
        raise ValueError("未找到任何可用的已打包项目。")

    if project_name:
        exact = [c for c in candidates if c.name == project_name]
        if exact:
            return [exact[0]]
        ci = [c for c in candidates if c.name.lower() == project_name.lower()]
        if ci:
            return [ci[0]]
        available = ", ".join(c.name for c in candidates)
        raise ValueError(f"未找到项目 '{project_name}'。可用项目: {available}")

    if len(candidates) == 1:
        return [candidates[0]]

    _render_candidates_table(candidates, title="已发现的 Pack 项目")
    prompt_hint = (
        "请输入项目编号、项目名（或输入 all 解包全部）"
        if allow_all
        else "请输入项目编号或项目名"
    )

    while True:
        choice = typer.prompt(prompt_hint).strip()
        if not choice:
            continue
        if allow_all and choice.lower() == "all":
            return list(candidates)
        if choice.isdigit():
            idx = int(choice)
            if 1 <= idx <= len(candidates):
                return [candidates[idx - 1]]
        for cand in candidates:
            if cand.name.lower() == choice.lower():
                return [cand]
        console.print("[yellow]输入无效，请输入有效的编号或项目名。[/yellow]")


def _candidates_from_registry(registry: ProjectRegistry) -> List[ProjectCandidate]:
    candidates: List[ProjectCandidate] = []
    for rec in registry.list_projects():
        packed_dir = Path(rec.output_dir)
        manifest = None
        if packed_dir.is_dir():
            manifest_file = manifest_path_for(packed_dir)
            if manifest_file.is_file():
                try:
                    manifest = load_manifest(manifest_file)
                except Exception:
                    manifest = None
        candidates.append(
            ProjectCandidate(
                name=rec.name,
                packed_dir=packed_dir,
                suffix=manifest.suffix if manifest else rec.suffix,
                file_count=len(manifest.files) if manifest else rec.file_count,
                updated_at=manifest.updated_at if manifest else rec.updated_at,
                origin="registry",
                source_dir=rec.source_dir,
                manifest=manifest,
            )
        )
    return candidates


def _candidates_from_path(root: Path) -> List[ProjectCandidate]:
    discovered = discover_manifests(root)
    return [
        ProjectCandidate(
            name=manifest.project,
            packed_dir=project_dir,
            suffix=manifest.suffix,
            file_count=len(manifest.files),
            updated_at=manifest.updated_at,
            origin="directory",
            manifest=manifest,
        )
        for project_dir, manifest in discovered
    ]


def _run_pack_workflow(
    path: Optional[Path],
    output: Optional[Path],
    suffix: Optional[str],
    project: Optional[str],
    recursive: Optional[bool],
    include: Optional[List[str]],
    exclude: Optional[List[str]],
    skip_no_ext: Optional[bool],
    use_gitignore: Optional[bool],
    sync: Optional[bool],
    incremental: bool,
    into_subdir: Optional[bool],
    config_path: Optional[Path],
    dry_run: bool,
    yes: bool,
    verbose: bool,
    preview_limit: int,
    register: bool,
    log_file: Optional[Path],
) -> None:
    setup_logger(verbose=verbose, log_file=log_file)
    registry = ProjectRegistry()

    # Load existing record if --project is specified and already recorded
    recorded: Optional[ProjectRecord] = (
        registry.get_project(project) if project else None
    )

    # Resolve source directory
    resolved_source: Optional[Path] = None
    if path is not None:
        resolved_source = path.resolve()
    elif recorded is not None:
        resolved_source = Path(recorded.source_dir).resolve()
    else:
        console.print("[bold red]错误:[/bold red] 请提供源工程目录 PATH，或指定已记录的 --project 名称。")
        raise typer.Exit(1)

    if not resolved_source.is_dir():
        console.print(f"[bold red]错误:[/bold red] 源工程目录不存在: {resolved_source}")
        raise typer.Exit(1)

    # Load pack.toml / .pack.toml if provided or auto-discovered in source directory
    cfg = PackConfig()
    effective_cfg_path = config_path or find_config_file(resolved_source)
    if effective_cfg_path is not None:
        try:
            cfg = load_pack_config(effective_cfg_path)
        except Exception as exc:
            console.print(f"[bold red]读取配置文件失败 ({effective_cfg_path}):[/bold red] {exc}")
            raise typer.Exit(1)

    rec_opts = recorded.options if recorded else {}

    effective_project = (
        project
        or cfg.project
        or (recorded.name if recorded else None)
        or resolved_source.name
    )

    # If user didn't pass -p explicitly, check if resolved project name has a saved record
    if recorded is None:
        recorded = registry.get_project(effective_project)
        rec_opts = recorded.options if recorded else {}

    effective_into_subdir = (
        into_subdir
        if into_subdir is not None
        else (cfg.into_subdir if cfg.into_subdir is not None else False)
    )

    # Resolve output directory
    resolved_output: Optional[Path] = None
    if output is not None:
        base_out = output.resolve()
        resolved_output = (
            base_out / effective_project if effective_into_subdir else base_out
        )
    elif cfg.output is not None:
        cfg_out_path = Path(cfg.output)
        if not cfg_out_path.is_absolute() and cfg.source_path is not None:
            cfg_out_path = (cfg.source_path.parent / cfg_out_path).resolve()
        else:
            cfg_out_path = cfg_out_path.resolve()
        resolved_output = (
            cfg_out_path / effective_project if effective_into_subdir else cfg_out_path
        )
    elif recorded is not None:
        resolved_output = Path(recorded.output_dir).resolve()
    else:
        console.print("[bold red]错误:[/bold red] 请通过 -o / --output 指定导出目标目录。")
        raise typer.Exit(1)

    effective_suffix = (
        suffix
        or cfg.suffix
        or (recorded.suffix if recorded else None)
        or ".bak"
    )
    effective_recursive = (
        recursive
        if recursive is not None
        else (
            cfg.recursive
            if cfg.recursive is not None
            else bool(rec_opts.get("recursive", True))
        )
    )
    effective_skip_no_ext = (
        skip_no_ext
        if skip_no_ext is not None
        else (
            cfg.skip_no_ext
            if cfg.skip_no_ext is not None
            else bool(rec_opts.get("skip_no_ext", False))
        )
    )
    effective_use_gitignore = (
        use_gitignore
        if use_gitignore is not None
        else (
            cfg.use_gitignore
            if cfg.use_gitignore is not None
            else bool(rec_opts.get("use_gitignore", True))
        )
    )
    effective_sync = (
        sync
        if sync is not None
        else (
            cfg.sync
            if cfg.sync is not None
            else bool(rec_opts.get("sync", False))
        )
    )

    if include is not None:
        effective_includes: List[str] = list(include)
    elif cfg.include:
        effective_includes = list(cfg.include)
    else:
        effective_includes = list(rec_opts.get("includes", []))

    if exclude is not None:
        effective_excludes: List[str] = list(exclude)
    elif cfg.exclude:
        effective_excludes = list(cfg.exclude)
    else:
        effective_excludes = list(rec_opts.get("excludes", []))

    try:
        with console.status("[bold cyan]正在扫描工程目录并计算文件校验值..."):
            plan: PackPlan = generate_pack_plan(
                source_dir=resolved_source,
                output_dir=resolved_output,
                suffix=effective_suffix,
                project=effective_project,
                recursive=effective_recursive,
                includes=effective_includes or None,
                excludes=effective_excludes or None,
                skip_no_ext=effective_skip_no_ext,
                use_gitignore=effective_use_gitignore,
                sync=effective_sync,
                incremental=incremental,
            )
    except Exception as exc:
        console.print(f"[bold red]生成打包计划失败:[/bold red] {exc}")
        raise typer.Exit(1)

    if not plan.items:
        console.print("[yellow]没有找到符合匹配条件的文件。[/yellow]")
        raise typer.Exit()

    _render_plan_table(
        title=f"Pack 预览 | 项目: {plan.project} -> {plan.output_dir}",
        items=plan.items,
        left_header="源文件相对路径",
        right_header="导出后路径",
        is_unpack=False,
        preview_limit=preview_limit,
        show_all=verbose,
    )
    console.print(
        f"摘要: 共 {plan.total_files} 个文件 | "
        f"[green]写入 {plan.copy_count}[/green] | "
        f"[dim]跳过未变更 {plan.skip_count}[/dim] | "
        f"[red]清理过期 {plan.delete_count}[/red]"
    )

    if dry_run:
        console.print("[bold blue][DRY-RUN][/bold blue] 预演结束，未修改任何磁盘文件。")
        raise typer.Exit()

    if not yes:
        confirmed = typer.confirm(
            f"确认将项目 '{plan.project}' 打包导出至 '{plan.output_dir}'？",
            default=False,
        )
        if not confirmed:
            console.print("[yellow]操作已取消。[/yellow]")
            raise typer.Exit()

    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
            transient=True,
        ) as progress:
            task_id = progress.add_task("正在执行打包导出...", total=len(plan.items))
            stats, manifest = execute_pack(
                plan,
                progress_callback=lambda _: progress.advance(task_id),
            )
    except Exception as exc:
        console.print(f"[bold red]执行打包时发生错误:[/bold red] {exc}")
        raise typer.Exit(1)

    if register:
        record = ProjectRecord(
            name=manifest.project,
            source_dir=str(resolved_source),
            output_dir=str(resolved_output),
            suffix=manifest.suffix,
            file_count=len(manifest.files),
            updated_at=manifest.updated_at,
            manifest_path=str(manifest_path_for(resolved_output)),
            options={
                "recursive": effective_recursive,
                "includes": effective_includes,
                "excludes": effective_excludes,
                "skip_no_ext": effective_skip_no_ext,
                "use_gitignore": effective_use_gitignore,
                "sync": effective_sync,
            },
        )
        registry.record_project(record)

    console.print(
        f"[bold green]打包完成[/bold green] 项目 '{manifest.project}': "
        f"写入 {stats.copied} 个 ({_format_bytes(stats.total_bytes)}), "
        f"跳过 {stats.skipped} 个, 清理 {stats.deleted} 个。"
    )
    console.print(f"[dim]清单已写入: {manifest_path_for(resolved_output)}[/dim]")
    if register:
        console.print(f"[dim]项目已记录至本地索引: {registry.path}[/dim]")


@app.command("pack")
def pack_cmd(
    path: Optional[Path] = typer.Argument(
        None,
        help="源工程文件夹路径（若指定已记录的 -p/--project 可省略）",
    ),
    output: Optional[Path] = typer.Option(
        None, "-o", "--output", help="导出的目标文件夹路径"
    ),
    suffix: Optional[str] = typer.Option(
        None, "-s", "--suffix", help="要添加的后缀（默认 .bak 或沿用配置/记录）"
    ),
    project: Optional[str] = typer.Option(
        None, "-p", "--project", help="项目名称标识（默认取源目录名）"
    ),
    recursive: Optional[bool] = typer.Option(
        None, "-r/-nr", "--recursive/--no-recursive", help="是否递归扫描子目录"
    ),
    include: Optional[List[str]] = typer.Option(
        None, "-i", "--include", help="白名单通配符，可多次指定（如 *.c）"
    ),
    exclude: Optional[List[str]] = typer.Option(
        None, "-e", "--exclude", help="黑名单目录/文件通配符，可多次指定"
    ),
    skip_no_ext: Optional[bool] = typer.Option(
        None, "--skip-no-ext/--include-no-ext", help="跳过无扩展名文件（如 Makefile）"
    ),
    use_gitignore: Optional[bool] = typer.Option(
        None,
        "--use-gitignore/--no-use-gitignore",
        help="自动读取源目录 .gitignore 并跳过 .git（默认开启）",
    ),
    sync: Optional[bool] = typer.Option(
        None,
        "--sync/--no-sync",
        help="清理目标目录中已从源工程删除的过期打包文件",
    ),
    incremental: bool = typer.Option(
        True,
        "--incremental/--full",
        help="跳过内容未变更的已有目标文件（默认开启）",
    ),
    into_subdir: Optional[bool] = typer.Option(
        None,
        "--into-subdir/--direct-output",
        help="在目标目录下按项目名创建子目录（适合多项目共用一个云端仓库）",
    ),
    config: Optional[Path] = typer.Option(
        None, "-c", "--config", help="指定 pack.toml 配置文件路径"
    ),
    dry_run: bool = typer.Option(False, "-d", "--dry-run", help="预演模式（不写磁盘）"),
    yes: bool = typer.Option(False, "-y", "--yes", help="跳过确认交互直接执行"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="输出详细日志并展开全部预览"),
    preview_limit: int = typer.Option(
        DEFAULT_PREVIEW_LIMIT,
        "--preview-limit",
        help="预览表格最大显示行数（0 表示不限制）",
    ),
    no_register: bool = typer.Option(
        False, "--no-register", help="不写入本地项目记录索引"
    ),
    log_file: Optional[Path] = typer.Option(None, "--log-file", help="将详细日志写入指定文件"),
) -> None:
    """扫描源工程、添加指定后缀导出，生成校验清单并记录项目。"""
    _run_pack_workflow(
        path=path,
        output=output,
        suffix=suffix,
        project=project,
        recursive=recursive,
        include=include,
        exclude=exclude,
        skip_no_ext=skip_no_ext,
        use_gitignore=use_gitignore,
        sync=sync,
        incremental=incremental,
        into_subdir=into_subdir,
        config_path=config,
        dry_run=dry_run,
        yes=yes,
        verbose=verbose,
        preview_limit=preview_limit,
        register=not no_register,
        log_file=log_file,
    )


@app.command("run")
def run_cmd(
    path: Path = typer.Argument(
        ..., help="源工程文件夹路径", exists=True, file_okay=False, dir_okay=True
    ),
    output: Path = typer.Option(..., "-o", "--output", help="导出的目标文件夹路径"),
    suffix: str = typer.Option(..., "-s", "--suffix", help="要添加的后缀 (例如 .bak)"),
    project: Optional[str] = typer.Option(
        None, "-p", "--project", help="项目名称标识（默认取源目录名）"
    ),
    recursive: bool = typer.Option(
        True, "-r/-nr", "--recursive/--no-recursive", help="是否递归处理内部子文件夹"
    ),
    target_type: TargetType = typer.Option(
        TargetType.file, "-t", "--target-type", help="兼容保留参数（推荐使用 pack 命令）"
    ),
    include: Optional[List[str]] = typer.Option(
        None, "-i", "--include", help="白名单通配符 (如 *.c)"
    ),
    exclude: Optional[List[str]] = typer.Option(
        None, "-e", "--exclude", help="黑名单文件夹/文件通配符 (如 .git, build, *.exe)"
    ),
    skip_no_ext: bool = typer.Option(
        False, "--skip-no-ext", help="跳过没有扩展名的文件 (如 Makefile)"
    ),
    use_gitignore: bool = typer.Option(
        False, "--use-gitignore/--no-use-gitignore", help="是否读取源目录 .gitignore"
    ),
    sync: bool = typer.Option(False, "--sync", help="清理目标目录中的过期打包文件"),
    dry_run: bool = typer.Option(False, "-d", "--dry-run", help="预演模式 (仅预览不生成)"),
    yes: bool = typer.Option(False, "-y", "--yes", help="跳过确认提示直接执行"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="显示详细预览与日志"),
) -> None:
    """兼容旧版入口，等价于 pack 命令。"""
    if target_type != TargetType.file:
        console.print(
            "[yellow]提示: pack/unpack 面向源码文件同步，将自动重建目录结构并仅对文件追加后缀。[/yellow]"
        )
    _run_pack_workflow(
        path=path,
        output=output,
        suffix=suffix,
        project=project,
        recursive=recursive,
        include=include,
        exclude=exclude,
        skip_no_ext=skip_no_ext,
        use_gitignore=use_gitignore,
        sync=sync,
        incremental=True,
        into_subdir=False,
        config_path=None,
        dry_run=dry_run,
        yes=yes,
        verbose=verbose,
        preview_limit=DEFAULT_PREVIEW_LIMIT,
        register=True,
        log_file=None,
    )


@app.command("unpack")
def unpack_cmd(
    path: Optional[Path] = typer.Argument(
        None,
        help="已打包目录或包含多个项目的多项目仓库目录；省略则从本地 pack 记录中选择项目",
    ),
    output: Optional[Path] = typer.Option(
        None, "-o", "--output", help="还原后的目标目录"
    ),
    project: Optional[str] = typer.Option(
        None, "-p", "--project", help="指定要解包还原的项目名称"
    ),
    unpack_all: bool = typer.Option(
        False, "--all", help="当目录包含多个已打包项目时，一次性全部解包"
    ),
    suffix: Optional[str] = typer.Option(
        None, "-s", "--suffix", help="无清单文件时的回退后缀剥离规则（例如 .bak）"
    ),
    verify: bool = typer.Option(
        True, "--verify/--no-verify", help="解包前校验 SHA-256 完整性（默认开启）"
    ),
    sync: bool = typer.Option(
        False, "--sync", help="清理目标目录中不在清单内的过期文件（保留 .git）"
    ),
    incremental: bool = typer.Option(
        True, "--incremental/--full", help="跳过内容未变更的已有目标文件（默认开启）"
    ),
    dry_run: bool = typer.Option(False, "-d", "--dry-run", help="预演模式（不写磁盘）"),
    yes: bool = typer.Option(False, "-y", "--yes", help="跳过确认交互直接执行"),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="输出详细日志并展开全部预览"),
    preview_limit: int = typer.Option(
        DEFAULT_PREVIEW_LIMIT,
        "--preview-limit",
        help="预览表格最大显示行数（0 表示不限制）",
    ),
    log_file: Optional[Path] = typer.Option(None, "--log-file", help="将详细日志写入指定文件"),
) -> None:
    """选择对应的 Pack 项目，按清单精准解除后缀并还原目录结构。"""
    setup_logger(verbose=verbose, log_file=log_file)
    registry = ProjectRegistry()

    selected_targets: List[Tuple[str, Path, Optional[str]]] = []

    if path is None:
        candidates = _candidates_from_registry(registry)
        if not candidates:
            console.print(
                "[yellow]本地尚未记录任何 Pack 项目。请先运行 'renamer pack'，或传入已拉取的打包目录路径。[/yellow]"
            )
            raise typer.Exit(1)
        try:
            chosen = _select_candidate(
                candidates,
                project_name=project,
                allow_all=True,
            )
        except ValueError as exc:
            console.print(f"[bold red]错误:[/bold red] {exc}")
            raise typer.Exit(1)

        if unpack_all:
            chosen = candidates

        for cand in chosen:
            if not cand.packed_dir.is_dir():
                console.print(
                    f"[bold red]错误:[/bold red] 项目 '{cand.name}' 的打包目录不存在: {cand.packed_dir}"
                )
                raise typer.Exit(1)
            selected_targets.append((cand.name, cand.packed_dir, cand.suffix))
    else:
        resolved_path = path.resolve()
        if not resolved_path.is_dir():
            console.print(f"[bold red]错误:[/bold red] 目录不存在: {resolved_path}")
            raise typer.Exit(1)

        discovered = _candidates_from_path(resolved_path)
        if discovered:
            if unpack_all:
                chosen = discovered
            else:
                try:
                    chosen = _select_candidate(
                        discovered,
                        project_name=project,
                        allow_all=True,
                    )
                except ValueError as exc:
                    console.print(f"[bold red]错误:[/bold red] {exc}")
                    raise typer.Exit(1)
            for cand in chosen:
                selected_targets.append((cand.name, cand.packed_dir, cand.suffix))
        else:
            if project:
                console.print(
                    f"[bold red]错误:[/bold red] 在 '{resolved_path}' 下未发现任何 {MANIFEST_FILENAME}，"
                    f"无法按项目名 '{project}' 选择。"
                )
                raise typer.Exit(1)
            selected_targets.append((resolved_path.name, resolved_path, suffix))

    multi_mode = len(selected_targets) > 1
    base_output = output.resolve() if output is not None else None
    if base_output is None:
        if yes:
            console.print("[bold red]错误:[/bold red] 使用 --yes 非交互模式时必须通过 -o / --output 指定目标目录。")
            raise typer.Exit(1)
        default_dir = (
            Path.cwd() / "unpacked"
            if multi_mode
            else Path.cwd() / f"{selected_targets[0][0]}_unpacked"
        )
        entered = typer.prompt("请输入解包还原的目标目录", default=str(default_dir))
        base_output = Path(entered).expanduser().resolve()

    plans: List[UnpackPlan] = []
    for proj_name, packed_dir, fallback_suffix in selected_targets:
        target_out = base_output / proj_name if multi_mode else base_output
        effective_suffix = suffix or fallback_suffix
        try:
            with console.status(f"[bold cyan]正在校验并分析项目 '{proj_name}'..."):
                plan = generate_unpack_plan(
                    packed_dir=packed_dir,
                    output_dir=target_out,
                    suffix=effective_suffix,
                    sync=sync,
                    incremental=incremental,
                    verify_hash=verify,
                )
            plans.append(plan)
        except Exception as exc:
            console.print(f"[bold red]解包计划生成失败 ({proj_name}):[/bold red] {exc}")
            raise typer.Exit(1)

    for plan in plans:
        mode_label = "Manifest 清单模式" if plan.used_manifest else f"后缀剥离模式 ({plan.suffix})"
        if not plan.items:
            console.print(f"[yellow]项目 '{plan.project}' 没有可还原的文件。[/yellow]")
            continue
        _render_plan_table(
            title=f"Unpack 预览 | 项目: {plan.project} [{mode_label}] -> {plan.output_dir}",
            items=plan.items,
            left_header="打包文件路径",
            right_header="还原后文件路径",
            is_unpack=True,
            preview_limit=preview_limit,
            show_all=verbose,
        )
        console.print(
            f"摘要: [green]写入 {plan.copy_count}[/green] | "
            f"[dim]跳过未变更 {plan.skip_count}[/dim] | "
            f"[red]清理过期 {plan.delete_count}[/red]"
        )

    non_empty_plans = [p for p in plans if p.items]
    if not non_empty_plans:
        raise typer.Exit()

    if dry_run:
        console.print("[bold blue][DRY-RUN][/bold blue] 预演结束，未修改任何磁盘文件。")
        raise typer.Exit()

    if not yes:
        confirmed = typer.confirm(
            f"确认解包还原 {len(non_empty_plans)} 个项目至 '{base_output}'？",
            default=False,
        )
        if not confirmed:
            console.print("[yellow]操作已取消。[/yellow]")
            raise typer.Exit()

    total_items = sum(len(p.items) for p in non_empty_plans)
    try:
        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
            transient=True,
        ) as progress:
            task_id = progress.add_task("正在执行解包还原...", total=total_items)
            for plan in non_empty_plans:
                stats = execute_unpack(
                    plan,
                    progress_callback=lambda _: progress.advance(task_id),
                )
                console.print(
                    f"[bold green]解包完成[/bold green] 项目 '{plan.project}' -> {plan.output_dir}: "
                    f"写入 {stats.copied} 个 ({_format_bytes(stats.total_bytes)}), "
                    f"跳过 {stats.skipped} 个, 清理 {stats.deleted} 个。"
                )
    except Exception as exc:
        console.print(f"[bold red]执行解包时发生错误:[/bold red] {exc}")
        raise typer.Exit(1)


@app.command("projects")
def projects_cmd(
    path: Optional[Path] = typer.Argument(
        None,
        help="可选：扫描指定目录（如拉取下来的云端仓库）内的所有已打包项目",
    ),
    remove: Optional[str] = typer.Option(
        None, "--remove", help="从本地记录中移除指定项目名"
    ),
    prune: bool = typer.Option(
        False, "--prune", help="清理本地记录中打包目录已不存在的失效条目"
    ),
) -> None:
    """查看本地已记录的 Pack 项目，或扫描目录中已打包的项目清单。"""
    registry = ProjectRegistry()

    if remove:
        if registry.remove_project(remove):
            console.print(f"[green]已从本地记录中移除项目 '{remove}'。[/green]")
        else:
            console.print(f"[yellow]未在本地记录中找到项目 '{remove}'。[/yellow]")
            raise typer.Exit(1)
        return

    if prune:
        removed = registry.prune_missing()
        if removed:
            console.print(f"[green]已清理 {len(removed)} 个失效项目记录:[/green] {', '.join(removed)}")
        else:
            console.print("[dim]没有需要清理的失效项目记录。[/dim]")
        return

    if path is not None:
        resolved = path.resolve()
        if not resolved.is_dir():
            console.print(f"[bold red]错误:[/bold red] 目录不存在: {resolved}")
            raise typer.Exit(1)
        candidates = _candidates_from_path(resolved)
        if not candidates:
            console.print(f"[yellow]在 '{resolved}' 下未发现任何 {MANIFEST_FILENAME}。[/yellow]")
            raise typer.Exit()
        _render_candidates_table(candidates, title=f"目录内发现的 Pack 项目 ({resolved})")
        return

    records = registry.list_projects()
    if not records:
        console.print(f"[yellow]本地索引为空 ({registry.path})。运行 'renamer pack' 后将自动记录项目。[/yellow]")
        raise typer.Exit()

    table = Table(title=f"本地已记录的 Pack 项目 ({registry.path})", show_lines=False)
    table.add_column("#", justify="right", style="bold cyan", width=4)
    table.add_column("项目名", style="bold")
    table.add_column("后缀", style="magenta")
    table.add_column("文件数", justify="right")
    table.add_column("源目录", style="dim")
    table.add_column("打包目录", style="cyan")
    table.add_column("更新时间", style="dim")
    table.add_column("状态", justify="center")

    for idx, rec in enumerate(records, start=1):
        status = (
            "[green]就绪[/green]"
            if rec.output_exists and rec.manifest_exists
            else "[yellow]无清单[/yellow]"
            if rec.output_exists
            else "[red]缺失[/red]"
        )
        table.add_row(
            str(idx),
            rec.name,
            rec.suffix,
            str(rec.file_count),
            rec.source_dir,
            rec.output_dir,
            rec.updated_at or "-",
            status,
        )

    console.print(table)


@app.command("verify")
def verify_cmd(
    path: Optional[Path] = typer.Argument(
        None,
        help="待校验目录（packed 模式为打包目录或仓库根目录；unpacked 模式为还原目录）",
    ),
    project: Optional[str] = typer.Option(
        None, "-p", "--project", help="指定要校验的项目名称"
    ),
    mode: VerifyModeOption = typer.Option(
        VerifyModeOption.packed,
        "--mode",
        "-m",
        help="校验目标类型：packed（打包目录）或 unpacked（还原目录）",
    ),
    manifest_dir: Optional[Path] = typer.Option(
        None,
        "--manifest-dir",
        help="unpacked 模式下指定 .pack-manifest.json 所在目录",
    ),
    check_extra: bool = typer.Option(
        False, "--check-extra", help="额外报告目标目录中未记录在清单内的多余文件"
    ),
) -> None:
    """根据 .pack-manifest.json 校验文件完整性和 SHA-256 哈希。"""
    registry = ProjectRegistry()
    manifest: Optional[PackManifest] = None
    target_dir: Optional[Path] = None

    if mode == VerifyModeOption.packed:
        if path is None:
            candidates = _candidates_from_registry(registry)
            try:
                chosen = _select_candidate(candidates, project_name=project, allow_all=False)[0]
            except ValueError as exc:
                console.print(f"[bold red]错误:[/bold red] {exc}")
                raise typer.Exit(1)
            target_dir = chosen.packed_dir
            manifest = chosen.manifest or load_manifest(chosen.packed_dir)
        else:
            resolved = path.resolve()
            discovered = _candidates_from_path(resolved)
            if not discovered:
                console.print(f"[bold red]错误:[/bold red] 在 '{resolved}' 下未找到 {MANIFEST_FILENAME}。")
                raise typer.Exit(1)
            try:
                chosen = _select_candidate(discovered, project_name=project, allow_all=False)[0]
            except ValueError as exc:
                console.print(f"[bold red]错误:[/bold red] {exc}")
                raise typer.Exit(1)
            target_dir = chosen.packed_dir
            manifest = chosen.manifest or load_manifest(chosen.packed_dir)
    else:
        # unpacked mode
        if manifest_dir is not None:
            manifest = load_manifest(manifest_dir.resolve())
        elif project:
            rec = registry.get_project(project)
            if rec is None:
                console.print(f"[bold red]错误:[/bold red] 本地记录中未找到项目 '{project}'。")
                raise typer.Exit(1)
            manifest = load_manifest(Path(rec.output_dir))
            if path is None:
                target_dir = Path(rec.source_dir).resolve()
        else:
            console.print("[bold red]错误:[/bold red] unpacked 模式请通过 --manifest-dir 或 -p/--project 指定清单来源。")
            raise typer.Exit(1)

        if target_dir is None:
            if path is None:
                console.print("[bold red]错误:[/bold red] 请提供待校验的还原目录 PATH。")
                raise typer.Exit(1)
            target_dir = path.resolve()

    assert manifest is not None and target_dir is not None
    verify_mode: VerifyMode = "packed" if mode == VerifyModeOption.packed else "unpacked"

    with console.status(f"[bold cyan]正在校验项目 '{manifest.project}' ({verify_mode})..."):
        issues = verify_directory(
            target_dir=target_dir,
            manifest=manifest,
            mode=verify_mode,
            check_extra=check_extra,
        )

    if not issues:
        console.print(
            f"[bold green]校验通过[/bold green] 项目 '{manifest.project}' "
            f"({len(manifest.files)} 个文件 SHA-256 全部一致)。"
        )
        return

    table = Table(title=f"校验异常列表 | 项目: {manifest.project}", show_lines=False)
    table.add_column("类型", style="red")
    table.add_column("文件路径")
    table.add_column("详情", style="dim")

    for issue in issues:
        table.add_row(issue.kind, issue.rel_path, issue.detail)

    console.print(table)
    console.print(f"[bold red]校验失败:[/bold red] 共发现 {len(issues)} 处异常。")
    raise typer.Exit(1)


if __name__ == "__main__":
    app()
