# Bulk Suffix Renamer

基于 Python 3.11+、Typer 与 Rich 构建的命令行工具，用于对源码工程目录执行确定性的批量后缀打包（`pack`）、多项目记录与发现（`projects`）、按项目选择解包还原（`unpack`）以及 SHA-256 完整性校验（`verify`）。

仓库已附带 Windows 单文件可执行程序 [dist/renamer.exe](dist/renamer.exe)，目标主机无需安装 Python 环境即可直接运行。

## 核心特性

- **开箱即用的独立 `.exe`**：拉取仓库后可直接执行 `dist\renamer.exe`，零运行时依赖。
- **双向确定性同步（`pack` / `unpack`）**：打包时生成可移植的 `.pack-manifest.json` 清单，记录原始相对路径、导出路径、文件大小与 SHA-256；还原时按清单精准恢复原始目录树与文件名，不会误伤原本自带同名后缀的文件。
- **项目记录与多项目选择**：
  - 每次执行 `pack` 自动将项目元数据记录至本地索引（默认 `~/.renamer/projects.json`，可通过环境变量 `RENAMER_REGISTRY` 覆盖）。
  - 执行 `unpack` 时，既可从本地记录中按编号或项目名选择解包，也可直接指向包含多个已打包子项目的同步仓库目录，自动发现所有项目并交互式选择或批量解包。
- **增量同步与过期清理（`--incremental` / `--sync`）**：自动跳过内容与哈希未变更的文件；开启 `--sync` 可清理源工程中已删除的过期打包文件，同时保护 `.git/` 等仓库核心文件。
- **规则与配置驱动**：支持自动读取源工程 `.gitignore` 并跳过 `.git/`、黑白名单通配符、跳过无扩展名文件（保留 `.gitignore` 等 dotfile），以及通过 `pack.toml` / `.pack.toml` 声明项目默认参数。
- **安全预演与完整性校验**：提供 `--dry-run` 预演表格、进度条与 `verify` 校验命令。

## 直接使用 `renamer.exe`（推荐，无需 Python）

在 Windows PowerShell 或 CMD 中进入 `tools\pack` 目录（或将 `dist` 目录加入系统 `PATH`），即可直接运行 `.\dist\renamer.exe`：

### 1. 打包工程并记录项目（主机 A）

将源码工程递归添加 `.shift` 后缀，导出到同步仓库下的独立子目录，同时生成 `.pack-manifest.json` 并写入本机项目记录：

```powershell
.\dist\renamer.exe pack "D:\projects\my_firmware" -o "D:\sync_repo" --into-subdir -s ".shift" --sync
```

> 若先预览变更而不写入磁盘，追加 `-d` / `--dry-run`；跳过确认提示追加 `-y`。

后续再次同步同一项目时，直接按项目名复用已记录的源路径、目标路径与过滤参数：

```powershell
.\dist\renamer.exe pack -p my_firmware -y
```

### 2. 查看已记录或已发现的项目

```powershell
# 查看本机记录的所有 Pack 项目
.\dist\renamer.exe projects

# 扫描拉取到本地的同步仓库中已打包的项目清单
.\dist\renamer.exe projects "D:\sync_repo"

# 移除或清理失效的本机项目记录
.\dist\renamer.exe projects --remove my_firmware
.\dist\renamer.exe projects --prune
```

### 3. 选择项目并解包还原（主机 B 或本机）

```powershell
# 场景 A：指向同步仓库根目录，按编号或项目名交互选择要解包的项目
.\dist\renamer.exe unpack "D:\sync_repo" -o "D:\workspace\my_firmware"

# 场景 B：按项目名直接解包指定项目
.\dist\renamer.exe unpack "D:\sync_repo" -p my_firmware -o "D:\workspace\my_firmware" -y

# 场景 C：不传路径，直接从本机记录的 Pack 项目列表中选择解包
.\dist\renamer.exe unpack

# 场景 D：一次性解包同步仓库中的全部项目
.\dist\renamer.exe unpack "D:\sync_repo" --all -o "D:\workspace" -y

# 场景 E：无 .pack-manifest.json 时按后缀规则回退还原
.\dist\renamer.exe unpack "D:\raw_packed_dir" -o "D:\workspace\restored" -s ".shift" -y
```

### 4. 校验文件完整性

```powershell
# 校验打包目录中所有文件的 SHA-256
.\dist\renamer.exe verify "D:\sync_repo" -p my_firmware

# 校验还原目录与打包清单是否一致
.\dist\renamer.exe verify "D:\workspace\my_firmware" --mode unpacked --manifest-dir "D:\sync_repo\my_firmware"
```

## 使用 `pack.toml` 声明项目配置

在源工程根目录下放置 `pack.toml` 或 `.pack.toml`，执行 `pack <source_dir>` 时会自动读取（命令行显式传入的参数优先级高于配置文件）：

```toml
[pack]
project = "my_firmware"
output = "../sync_repo"
into_subdir = true
suffix = ".shift"
use_gitignore = true
sync = true
skip_no_ext = false
exclude = ["build", "*.bin", "*.elf"]
include = ["*.c", "*.h", "CMakeLists.txt"]
```

## CLI 命令一览

| 命令 | 说明 |
| :--- | :--- |
| `pack [PATH]` | 扫描源工程、添加后缀导出、写入 `.pack-manifest.json` 并记录项目 |
| `unpack [PATH]` | 从目录发现或本地记录中选择项目，按清单（或回退后缀）精准还原并校验 SHA-256 |
| `projects [PATH]` | 列出本地已记录项目或扫描目录内的打包项目；支持 `--remove` 与 `--prune` |
| `verify [PATH]` | 按 `.pack-manifest.json` 校验打包目录或还原目录的完整性和 SHA-256 |
| `run PATH` | 兼容旧版入口，参数映射到 `pack` |

## 从源码安装与二次开发

### 环境要求

- Python 3.11+
- Windows / Linux / macOS

### 安装依赖

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### 运行单元测试

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```

### 重新打包 `renamer.exe`

在干净的虚拟环境中执行以下命令，产物生成于 `dist/renamer.exe`：

```powershell
pyinstaller --onefile --name renamer --paths src --collect-submodules rich._unicode_data --clean .\src\renamer\__main__.py
```
