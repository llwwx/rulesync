<div align="center">

# rulesync

**一份 Markdown 规则源，同步七种工具目标，CI 自动发现规则漂移。**

基于单一事实来源（Single Source of Truth），确定性生成并校验 `CLAUDE.md`、`AGENTS.md`、Cursor `.mdc`、GitHub Copilot、Gemini 与 Windsurf 规则文件。

[![CI](https://github.com/llwwx/rulesync/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/llwwx/rulesync/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-4c566a)](#支持的-ai-编程工具)
[![Dependencies](https://img.shields.io/badge/dependencies-PyYAML%20only-009688)](#实证性能与工程严谨性)
[![Property tests](https://img.shields.io/badge/tests-Hypothesis-2ea043)](#实证性能与工程严谨性)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**[`English`](README.md) \| `简体中文`**

[核心特性](#核心特性) • [支持工具](#支持的-ai-编程工具) • [快速上手](#30-秒快速上手) • [配置说明](#配置文件说明) • [CI 与 pre-commit](#ci-与-pre-commit-集成) • [性能与严谨性](#实证性能与工程严谨性)

<br>

<img src="assets/terminal-demo.svg" width="780" alt="rulesync 终端演示">

</div>

---

## 30 秒快速上手

需要 Python 3.10+ 和 Git。安装本项目源码（仅依赖 PyYAML）：

```bash
git clone https://github.com/llwwx/rulesync.git
cd rulesync
python -m pip install .
cd ..
```

从全新目录开始，避免误修改已有规则：

```bash
mkdir rulesync-demo
cd rulesync-demo
rulesync init
rulesync sync
rulesync check --diff
```

实测初始模板创建四个启用目标，最后输出：

```text
All 4 target(s) are in sync.
```

日常只编辑 `.rulesync/rules.md`，然后运行 `rulesync sync`。当生成文件被人工修改，`rulesync check --diff` 通过退出码 1 和逐行差异定位漂移。

### 接管现有项目的规则

先确认要保留哪份规则，例如 `CLAUDE.md`。以下命令先导入，再查看将发生的操作：

```bash
rulesync init --from CLAUDE.md
rulesync sync --dry-run --force
```

> [!IMPORTANT]
> 普通 `rulesync sync` 遇到未受控文件会拒绝整批写入。请先备份已有文件并审阅预览，确认其他目标中的独有规则已合并到源文件，再显式运行 `rulesync sync --force` 完成接管。后续使用不带 `--force` 的日常同步与 `check --diff`。

---

## 痛点与架构原理

团队同时使用多款 AI 编程助手时，往往要在仓库根目录手工维护五六份内容雷同的规则文件。随着日常迭代推进，局部手改会迅速导致各工具规范互相矛盾。`rulesync` 将单一 Markdown 规则源确定性编译为各工具的原生格式，并通过 CI 与 `pre-commit` 实现逐字节一致性闭环守护。

```text
Before（根目录 6 份手写副本各自漂移）            After（单一事实来源 + 确定性同步与 CI 校验）
my-repo/                                         my-repo/
├── AGENTS.md                                    ├── .rulesync/
├── CLAUDE.md                                    │   └── rules.md          <-- 唯一维护入口 (SSOT)
├── GEMINI.md                                    ├── .rulesync.yaml        <-- 声明启用目标与选项
├── .cursorrules                                 ├── AGENTS.md             (由 rulesync 受控生成)
├── .windsurfrules                               ├── CLAUDE.md             (由 rulesync 受控生成)
├── .cursor/rules/project.mdc                    ├── .cursor/rules/project.mdc
└── .github/copilot-instructions.md              └── .github/copilot-instructions.md
```

```mermaid
flowchart LR
    SRC[".rulesync/rules.md (单一事实来源)"] --> ENG["rulesync 引擎 (UTF-8 LF 归一 + 锚定 SHA-256 受控头 + 原子写盘)"]
    CFG[".rulesync.yaml (目标声明与选项)"] --> ENG
    ENG --> T1["AGENTS.md (Codex / Amp)"]
    ENG --> T2["CLAUDE.md (Claude Code)"]
    ENG --> T3[".cursor/rules/*.mdc (YAML Frontmatter)"]
    ENG --> T4[".github/copilot-instructions.md"]
    ENG --> T5["GEMINI.md / .windsurfrules / .cursorrules"]
    T1 --> CHK["rulesync check --diff (pre-commit & GitHub Actions)"]
    T2 --> CHK
    T3 --> CHK
    T4 --> CHK
    T5 --> CHK
```

---

## 核心特性

- **唯一运行时依赖与毫秒级冷启动**：仅依赖 Python 标准库（`argparse`）与 `PyYAML`（自动启用 LibYAML C 加速）。纯本地文件读写、零网络请求、零遥测、无后台常驻进程。
- **位置锚定受控头、全或无（All-or-Nothing）冲突预检与全路径 `os.lstat` 防护**：所有生成文件均注入严格锚定位置的 `<!-- rulesync:managed:v1 | source: ... | sha256: ... | DO NOT EDIT -->` 受控头。若目标路径存在未受控手写文件，默认整批阻断且零字节改动；对 `config`、`source`、`--from`、`output` 全路径逐级执行 `os.lstat` 校验，即使传入 `--force` 也绝不覆盖目录或跟随符号链接越界。
- **原生适配 Cursor `.mdc` 首行 YAML Frontmatter**：严格保证 `.mdc` 第 1 行为 `---`，将未配置的 `globs` 干净序列化为 `globs:`（杜绝 `globs: null`），对任意特殊 Unicode 与控制字符执行无损单行转义，并将受控头紧贴闭合 `---` 之后。
- **跨平台确定性二进制 UTF-8 LF 与 `os.replace` 崩溃原子替换**：自动剥离 UTF-8 BOM、将 CRLF/CR 统一归一为 LF（`\n`）；采用同目录临时文件 + `os.replace` 崩溃原子写盘（完整继承原有文件权限或当前进程 POSIX `umask`），一致态直接走内存字节比对（`memcmp`）快速短路以保留文件 `mtime`。
- **双层哈希精准漂移归因**：`rulesync check --diff` 同时比对完整期望字节流与头部嵌入的源规则 `sha256`，精准区分“源规则已更新未同步”、“生成文件被局部手改”、“`.rulesync.yaml` 选项变更”与“CRLF/BOM 换行污染”。

---

## 支持的 AI 编程工具

所有内置目标均支持通过 `targets.<name>.output` 自定义项目内相对输出路径（自动执行路径越界拦截与路径碰撞校验）。

| Target 名称 | 对应 AI 工具 / 生态 | 默认输出路径 | 文件格式与受控头位置 |
| :--- | :--- | :--- | :--- |
| `agents` | OpenAI Codex / Amp / 通用 `AGENTS.md` | `AGENTS.md` | 标准 Markdown + 第 1 行 HTML 受控头 |
| `claude` | Anthropic Claude Code | `CLAUDE.md` | 标准 Markdown + 第 1 行 HTML 受控头 |
| `gemini` | Google Gemini CLI / Code Assist | `GEMINI.md` | 标准 Markdown + 第 1 行 HTML 受控头 |
| `copilot` | GitHub Copilot | `.github/copilot-instructions.md` | 标准 Markdown + 第 1 行 HTML 受控头 |
| `cursor` | Cursor IDE（现代 `.mdc` 规则） | `.cursor/rules/project.mdc` | 首行 YAML Frontmatter（`description`、`globs`、`alwaysApply`）+ 闭合 `---` 后受控头 |
| `cursor-legacy` | Cursor IDE（旧版根目录规则） | `.cursorrules` | 标准 Markdown + 第 1 行 HTML 受控头 |
| `windsurf` | Windsurf IDE | `.windsurfrules` | 标准 Markdown + 第 1 行 HTML 受控头 |

---

### 配置文件说明

`.rulesync.yaml` 支持简洁的布尔值简写与完整字典配置混用：

```yaml
version: 1
source: .rulesync/rules.md

targets:
  agents: true          # -> AGENTS.md
  claude: true          # -> CLAUDE.md
  gemini: false         # -> GEMINI.md（默认禁用；仍可通过 `-t gemini` 显式单点执行）
  copilot: true         # -> .github/copilot-instructions.md
  windsurf: false       # -> .windsurfrules
  cursor-legacy: false  # -> .cursorrules

  cursor:
    enabled: true
    output: .cursor/rules/project.mdc
    options:
      description: "Project coding standards and rules managed by rulesync"
      globs:            # 留空渲染为 `globs:`，也支持字符串或字符串列表
      always_apply: true
```

### CLI 命令速查

所有命令均支持在根命令或子命令位置传入 `-c / --config <path>`（工作区根目录始终锚定于该配置文件所在父目录）以及 `--no-color`。

| 命令 | 核心参数 | 功能说明 |
| :--- | :--- | :--- |
| `rulesync init` | `--from <file>`, `--source <rel>`, `-f/--force` | 初始化 `.rulesync.yaml` 与 `.rulesync/rules.md`（导入时自动剥离 `.mdc` Frontmatter 与旧受控头）。 |
| `rulesync sync` | `-t/--target <name>`, `-n/--dry-run`, `-f/--force` | 渲染并以二进制 UTF-8 LF 原子写入启用（或 `-t` 指定）的目标规则文件。 |
| `rulesync check` | `-t/--target <name>`, `--diff` | 校验目标文件是否存在、携带合法锚定受控头且与期望字节流完全一致。 |
| `rulesync clean` | `-t/--target <name>`, `-n/--dry-run` | 仅安全清理带有 `rulesync` 受控标记的文件；未受控文件与父目录原样保留。 |

### 退出码契约

| 退出码 | 语义说明 |
| :---: | :--- |
| `0` | 执行成功 / 所有受检目标与源规则严格一致。 |
| `1` | 检测到内容或换行符漂移、目标文件缺失、未受控文件冲突，或目标路径不安全（目录/符号链接）。 |
| `2` | 配置或命令行参数错误（YAML 语法/Schema 错误、重复键、配置或源文件缺失、未知/未声明 `--target`、路径碰撞）。 |

---

## CI 与 `pre-commit` 集成

### GitHub Actions

```yaml
name: Verify AI Rules

on: [push, pull_request]

permissions:
  contents: read

jobs:
  rulesync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install git+https://github.com/llwwx/rulesync.git
      - run: rulesync check --diff
```

### `pre-commit`

在项目的 `.pre-commit-config.yaml` 中添加：

```yaml
repos:
  - repo: https://github.com/llwwx/rulesync
    rev: v0.1.0
    hooks:
      - id: rulesync-check
```

---

## 实证性能与工程严谨性

保留 v0.1.0 的原始性能记录如下，实际指标随 Python 环境与负载变化，可通过 `python scripts/bench.py` 与 `pytest -v` 复验：

| 工程维度 | `v0.1.0` 实测指标 |
| :--- | :--- |
| **核心包体规模** | 仅 **5** 个核心 Python 模块（`~930 SLOC`，100% 静态类型注解，`.whl` 包体积 `~21 KB`） |
| **运行时第三方依赖** | **1** 个（仅 `PyYAML`，无 `typer` / `rich` / `pydantic` 重型依赖链；`check` 冷启动导入模块数削减 `61.8%`） |
| **内存渲染吞吐量** | **> 1,030,000 次目标渲染/秒**（约 `147,600` 套全量 7 目标渲染/秒，内置零状态机开销的单行 YAML Frontmatter 序列化器） |
| **一致态磁盘校验** | 单遍 `os.lstat`（含父目录安全前缀缓存）+ `memcmp` 字节相等快速短路 |
| **自动化验证矩阵** | 原始基准含 **67** 项单元/CLI/Hypothesis 属性测试；最近本地回归复验 **71 项通过** |

<details>
<summary><b>经 Hypothesis 属性测试验证的 6 大形式化不变量（点击展开）</b></summary>

<br>

| 核心不变量 | 形式化性质保证 |
| :--- | :--- |
| **1. BOM 与换行归一化幂等性** | 任意混入 UTF-8 BOM、`\r\n`、`\r`、`\n` 及任意数量尾随换行的文本，归一化后恒产出相同的纯 LF 文本与 `SHA-256` 摘要（`N(N(s)) == N(s)`）。 |
| **2. 受控头无损双射与位置锚定** | 含 `\|`、`-->`、`%` 或特殊 Unicode 空白的源路径可无损编解码往返；非锚定位置（正文任意行）出现的合法受控头绝不会在 `sync` 或 `clean` 中触发误判。 |
| **3. 任意 Unicode `.mdc` 往返等价** | 任意合法 UTF-8 的 `description` / `globs`（含冒号、引号、换行、`---`、YAML 关键字、Emoji 及控制字符 `\x00`–`\x1f`、`\x85`、`\u2028`、`\u2029`）均序列化为单物理行，经 `yaml.safe_load` 解析后与输入字典 100% 等价。 |
| **4. 工作区全路径 `os.lstat` 封闭** | `config`、`source`、`--from` 与所有 `target.output` 词法上严格封闭于 `project_root` 内且两两无碰撞，并逐级通过 `os.lstat` 阻断符号链接/重解析点越界逃逸。 |
| **5. Unified Diff 字面量与缩进零损** | `--diff` 完整保留 `- item` 无序列表上下文行的前导空格前缀（绝不退化为删除行），并原样输出 `[bold]x[/bold]`、`[/]`、`[link](url)`、`\[TODO]` 等方括号字面量。 |
| **6. 全或无预检与崩溃原子落盘** | 多目标批量 `sync` 中只要存在任一冲突即在预检阶段整批中止，工作区字节快照前后 100% 不变；实际落盘采用同目录临时文件 + `os.replace` 原子替换。 |

</details>

---

## 1 行代码扩展新工具

内置适配器声明在 `src/rulesync/adapters.py` 的不可变规格表 `ADAPTER_REGISTRY` 中。新增一个标准 Markdown 规则工具仅需添加 1 行 `TargetSpec`：

```python
ADAPTER_REGISTRY: dict[str, TargetSpec] = {
    spec.name: spec
    for spec in (
        # ... 现有内置目标 ...
        TargetSpec("cline", ".clinerules", "Cline project rules (.clinerules)"),
    )
}
```

若目标工具要求首行 YAML Frontmatter，在 `TargetSpec` 中传入 `frontmatter=True` 即可（详见 `src/rulesync/adapters.py` 中的 `serialize_cursor_frontmatter`）。

---

## 常见问题、能力边界与贡献

- **UNMANAGED / CONFLICT：**先按接管流程执行 dry-run，不要直接强制覆盖来消除报错。
- **DRIFT：**修改单一源文件再同步，使用 `rulesync check --diff` 定位生成文件、规则源或配置差异。
- **YAML 或路径无效：**检查重复键、重叠目标路径和非普通文件，配置文件所在目录始终为工作区根目录。
- **能力边界：**校验确定性字节一致性及文件布局，不判断规则语义、不保证智能体服从规则，也不保证多个文件在 I/O 故障下形成事务级原子操作。受控摘要用于标记内容，而非密码学签名。

贡献者可运行：

```bash
python -m pip install -e ".[dev]"
python -m pytest -v
rulesync check --diff
python scripts/bench.py
```

请阅读[仓库规则](AGENTS.md)，并为修复提供最小配置和回归用例。

## 开源许可

本项目基于 [MIT License](LICENSE) 开源发布。
