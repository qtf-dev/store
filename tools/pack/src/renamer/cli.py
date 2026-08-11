from enum import Enum
from pathlib import Path
from typing import List, Optional

import typer
from rich.console import Console
from rich.table import Table

from .core import execute_export, generate_export_plan

# 这就是报错中提示找不到的 app 定义
app = typer.Typer(
    help="Professional Bulk Suffix Generator - 批量重命名与同步导出工具",
    add_completion=False,
    no_args_is_help=True,
)
console = Console()


class TargetType(str, Enum):
    file = "file"
    dir = "dir"
    both = "both"


@app.callback()
def main():
    """
    批量文件后缀添加与目标目录导出工具
    """
    pass


@app.command()
def run(
    path: Path = typer.Argument(
        ..., help="源工程文件夹路径", exists=True, file_okay=False, dir_okay=True
    ),
    output: Path = typer.Option(..., "-o", "--output", help="导出的目标文件夹路径"),
    suffix: str = typer.Option(..., "-s", "--suffix", help="要添加的后缀 (例如 .bak)"),
    recursive: bool = typer.Option(
        True, "-r/-nr", "--recursive/--no-recursive", help="是否递归处理内部子文件夹"
    ),
    target_type: TargetType = typer.Option(
        TargetType.file, "-t", "--target-type", help="处理目标类型"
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
    dry_run: bool = typer.Option(False, "-d", "--dry-run", help="预演模式 (仅预览不生成)"),
    yes: bool = typer.Option(False, "-y", "--yes", help="跳过确认提示直接执行"),
):
    """
    扫描源文件夹及深层子目录文件，添加指定后缀并生成导出到目标位置。
    """
    source_dir = path.resolve()
    output_dir = output.resolve()

    with console.status("[bold cyan]正在深度扫描工程目录树..."):
        plan = generate_export_plan(
            source_dir=source_dir,
            output_dir=output_dir,
            suffix=suffix,
            recursive=recursive,
            target_type=target_type.value,
            includes=include,
            excludes=exclude,
            skip_no_ext=skip_no_ext,
        )

    if not plan:
        console.print("[yellow]⚠ 没有找到符合匹配条件的文件。[/yellow]")
        raise typer.Exit()

    table = Table(title=f"🗂️ 导出生成预览 (导出至: {output_dir})", show_lines=True)
    table.add_column("源文件相对路径", style="dim")
    table.add_column("导出后新文件路径", style="cyan")

    for src_p, dst_p in plan:
        table.add_row(
            str(src_p.relative_to(source_dir)), str(dst_p.relative_to(output_dir))
        )

    console.print(table)

    if dry_run:
        console.print(
            f"\n[bold blue][DRY-RUN][/bold blue] 预演结束，预计生成 {len(plan)} 个文件，未修改任何磁盘内容。"
        )
        raise typer.Exit()

    if not yes:
        confirm = typer.confirm(
            f"即将导出 {len(plan)} 个文件到目录 '{output_dir}'，确认执行？", default=False
        )
        if not confirm:
            console.print("[yellow]操作已取消。[/yellow]")
            raise typer.Exit()

    try:
        execute_export(plan)
        console.print(f"🎉 [bold green]成功导出 {len(plan)} 个文件至目标目录！[/bold green]")
    except Exception as e:
        console.print(f"[bold red]❌ 执行过程中发生错误: {e}[/bold red]")
        raise typer.Exit(1)


if __name__ == "__main__":
    app()