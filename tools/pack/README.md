# Bulk Suffix Renamer (批量文件后缀生成与同步导出工具)

一个基于 Python 3.11+、Typer 和 Rich 构建的专业级命令行工具，支持对指定工程目录下的文件深层递归处理、精准过滤并添加后缀，非破坏性地同步导出到目标位置。

## ✨ 核心特性

- **非破坏性导出**：保持原工程文件不动，自动在目标路径重建深层目录结构并生成新文件。
- **智能目录树剪枝**：遇到排除的文件夹（如 `.git`、`build`）直接跳过递归，大幅提升处理速度。
- **灵活过滤规则**：支持黑白名单通配符过滤、目标类型选择（仅文件/仅文件夹）、以及跳过无扩展名文件。
- **预演模式 (Dry-Run)**：正式执行前展示高亮对比表格，确认无误再写入磁盘，保障磁盘安全。

## 🚀 快速上手

### 环境要求
- Windows 10/11
- Python 3.11+

### 安装步骤

```powershell
# 1. 克隆仓库
git clone [https://github.com/your-username/bulk-suffix-renamer.git](https://github.com/your-username/bulk-suffix-renamer.git)
cd bulk-suffix-renamer

# 2. 创建并激活虚拟环境
python -m venv .venv
(Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned) ; (& .\.venv\Scripts\Activate.ps1)  

# 3. 以可编辑模式安装
pip install -e .
```

## 📖 使用教程

### 基本用法

将 `source_dir` 下的所有文件递归添加 `.bak` 后缀，并导出到 `output_dir`：

```powershell
renamer run "D:\path\to\source_dir" -o "D:\path\to\output_dir" -s ".bak"
```

### 高级过滤示例

跳过 `.git` 与 `build` 目录、排除 `.exe` 文件、跳过无扩展名文件（如 `Makefile`），且仅处理 `.c` 与 `.h` 文件：

```powershell
renamer run "D:\projects\sollar_can_tool" `
  -o "D:\projects\output" `
  -s ".bak" `
  -e ".git" `
  -e "build" `
  -e "*.exe" `
  -i "*.c" `
  -i "*.h" `
  --skip-no-ext `
  --dry-run
```

### CLI 参数一览

| 参数 / 选项 | 简写 | 说明 |
| :--- | :--- | :--- |
| `PATH` | - | **[必填]** 源工程文件夹路径 |
| `--output` | `-o` | **[必填]** 导出的目标文件夹路径 |
| `--suffix` | `-s` | **[必填]** 要添加的后缀 (例如 `.bak` 或 `_v1`) |
| `--recursive` / `--no-recursive` | `-r`/`-nr` | 是否递归处理子文件夹（默认：开启） |
| `--include` | `-i` | 白名单通配符，可多次指定（如 `-i "*.c" -i "*.h"`） |
| `--exclude` | `-e` | 黑名单文件夹/文件通配符，可多次指定（如 `-e ".git" -e "build"`） |
| `--skip-no-ext` | - | 跳过没有扩展名的文件（如 `Dockerfile`、`Makefile`） |
| `--dry-run` | `-d` | 预演模式，仅预览变更不写入磁盘 |
| `--yes` | `-y` | 跳过确认交互，直接执行 |

## 🛠️ 打包为独立 .exe

项目依赖 `PyInstaller` 打包为无运行时依赖的单文件可执行程序：

```powershell
pip install pyinstaller
pyinstaller --onefile --name renamer --clean .\src\renamer\cli.py
```
打包产物将存储于 `dist/renamer.exe`。