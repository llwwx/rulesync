<div align="center">

<img src="assets/banner.zh-CN.svg" width="100%" alt="rulesync · 一个受管文件发生冲突时，四个默认目标一并停止写入">

**从一份 Markdown 生成四种编程助手的指令文件，在 CI 中查看偏差，并在同步前保护本地改动。**

[English](README.md) · **简体中文** · [CI](https://github.com/llwwx/rulesync/actions/workflows/ci.yml) · [许可](LICENSE)

[为什么需要 rulesync？](#为什么需要-rulesync) · [快速上手](#快速上手) · [解读结果](#解读结果) · [输入、输出与退出码](#输入输出与退出码) · [发布前验证](#发布前验证)

</div>

某个编辑器里的新增指令可能还没合回共享规则。先查看差异，再用 `--protect-edits` 在受管文件被手动改动时暂停重新生成。

## 快速上手

**用 Python 3.10+ 和 Git 在一分钟内试跑** · 从 `.rulesync/rules.md` 生成四份指令文件。请在全新目录试跑，运行时只依赖 PyYAML。

```bash
git clone https://github.com/llwwx/rulesync.git
python -m pip install ./rulesync
mkdir rulesync-demo
cd rulesync-demo
rulesync init
rulesync sync --protect-edits
rulesync check --diff
```

默认模板生成 `AGENTS.md`、`CLAUDE.md`、Copilot 指令和 Cursor 规则。检查通过后显示以下摘要。

```text
All 4 target(s) are in sync.
```

日常编辑 `.rulesync/rules.md`。**普通 `sync` 会覆盖受管文件中的手动改动。** 加上 `--protect-edits` 后，发现冲突会在写入前停止整批同步。这项检查用于防止意外丢失改动。如果标记和正文被一起改写且摘要匹配，仍可能通过检查。

## 为什么需要 rulesync？

一个编辑器收到了新测试规则，另一个仍使用旧指令，直接手改 `AGENTS.md` 还可能在重新生成时丢失。把公共规则放在可审阅的源文件里，按目标工具生成，再逐字节检查。

<img src="assets/concept.zh-CN.svg" width="100%" alt="一个受管文件发生冲突时，四个默认目标一并停止写入">

源规则已更新，同时有人手动修改了 **AGENTS.md**。这次带保护的同步在预检阶段发现一处冲突，整批停止，其他三个目标也保持原样。

### 保留同事的手动改动

假设有人向 `AGENTS.md` 追加了 `Local edit`，同时源规则也发生变化。先预览这次同步，再查看逐行差异。

```bash
rulesync sync --protect-edits --dry-run
rulesync check --diff
```

预览返回 `1`。实际同步时，同样会在预检阶段停止。

```text
Sync aborted: 1 conflict(s) detected. No files were modified.
```

| 发生的变化 | 启用保护后的行为 |
| --- | --- |
| 只修改源正文，或目标文件缺失 | 刷新未被手改的生成文件，补建缺失目标。 |
| 只增加 UTF-8 BOM 或改为 CRLF/CR | 恢复 UTF-8 LF。字节完全一致的目标保留修改时间。 |
| 目标正文、标记、来源路径或文档结构变化 | 停止选中目标的整批同步。请审阅差异，将有价值的改动合并到源文件。 |
| Cursor 文件头或目标选项变化 | 停止并等待复核。标记只记录源正文，修改配置选项和手改文件头可能产生相同差异。 |

确认后先备份想保留的本地内容。需要单独重新生成一个受管文件时，按目标运行 `rulesync sync -t agents` 或 `rulesync sync -t cursor`。随后重新执行带保护的同步并检查。保护参数只适用于 `sync`。原子替换以单个文件为单位，预检无法回滚批量写入中途发生的 I/O 故障。

### 接管现有项目的规则

先确认要保留哪份规则，例如 `CLAUDE.md`。以下命令先导入，再查看将发生的操作：

```bash
rulesync init --from CLAUDE.md
rulesync sync --dry-run --force
```

> [!IMPORTANT]
> 普通 `rulesync sync` 遇到未受控文件会拒绝整批写入。请先备份已有文件并审阅预览，确认其他目标中的独有规则已合并到源文件，再显式运行 `rulesync sync --force` 完成接管。后续使用不带 `--force` 的日常同步与 `check --diff`。

---

<img src="assets/demo.zh-CN.svg" width="100%" alt="初次检查通过，手动改动后带保护同步停止写入，最后检查发现四项差异">

[查看终端差异](assets/terminal-demo.svg)。在一次性示例目录中，向 `.rulesync/rules.md` 追加 `New rule`，并向 `AGENTS.md` 追加 `Local edit`，再运行带保护的同步。用 `rulesync check --diff` 查看改动，决定保留哪些内容。

## 解读结果

配置文件所在目录就是项目根目录。适配器分别生成头部和正文，检查时只读现存文件。下面在临时目录运行，不会替换当前项目的工具配置。

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from rulesync.engine import run_check, run_init, run_sync

with TemporaryDirectory() as folder:
    config = Path(folder) / ".rulesync.yaml"
    run_init(config)
    run_sync(config, protect_edits=True)
    report = run_check(config)
    assert report.ok and len(report.items) == 4
    target = Path(folder) / "AGENTS.md"
    target.write_bytes(target.read_bytes() + b"Local edit\n")
    assert run_sync(config, protect_edits=True).blocked
    assert target.read_bytes().endswith(b"Local edit\n")
```

安装后可将这条命令加入 CI，检查示例是否通过。

```bash
rulesync check --diff
```

## 输入、输出与退出码

| 项目 | 约束 |
| --- | --- |
| `--config` | 选择 YAML 配置文件。输出路径相对于配置文件所在目录解析。 |
| `sync --dry-run` | 预览写入计划。覆盖现存文件之前先审查冲突。 |
| `sync --protect-edits` | 用生成时的标记核对正文，再按当前配置比对文档结构。可搭配 `--dry-run` 和 `-t`，与 `--force` 同用返回 `2`。 |
| `check --diff` | 比较预期与实际字节，包括换行符。检查不会写入文件。 |

`0` 已同步 · `1` 文件偏差、冲突或缺少目标 · `2` 配置或用法有误。

手动修改后，用 JSON 表示的 `CheckReport` 部分属性。命令行输出文本。

```json
{"ok": false, "issue_count": 1}
```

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
- **偏差诊断**会比对完整输出字节与标记中的源摘要。即使源摘要同时发生变化，`rulesync check --diff` 仍会提示目标文件的本地改动。请配合 Cursor 配置选项复核文件头。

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
| `rulesync sync` | `-t/--target <name>`, `-n/--dry-run`, `--protect-edits` 或 `-f/--force` | 渲染选中目标，并以 UTF-8 LF 格式逐个原子替换有变化的文件。 |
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
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0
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
| **自动化验证矩阵** | 原始基准含 **67** 项测试。当前测试还覆盖同步保护、同时修改源和目标、编码修复及全部七种适配器。 |

<details>
<summary><b>经 Hypothesis 属性测试验证的 6 大形式化不变量（点击展开）</b></summary>

<br>

| 核心不变量 | 形式化性质保证 |
| :--- | :--- |
| **1. BOM 与换行归一化幂等性** | 任意混入 UTF-8 BOM、`\r\n`、`\r`、`\n` 及任意数量尾随换行的文本，归一化后恒产出相同的纯 LF 文本与 `SHA-256` 摘要（`N(N(s)) == N(s)`）。 |
| **2. 受控头无损双射与位置锚定** | 含 `\|`、`-->`、`%` 或特殊 Unicode 空白的源路径可无损编解码往返；非锚定位置（正文任意行）出现的合法受控头绝不会在 `sync` 或 `clean` 中触发误判。 |
| **3. 任意 Unicode `.mdc` 往返等价** | 任意合法 UTF-8 的 `description` / `globs`（含冒号、引号、换行、`---`、YAML 关键字、Emoji 及控制字符 `\x00`–`\x1f`、`\x85`、`\u2028`、`\u2029`）均序列化为单物理行，经 `yaml.safe_load` 解析后与输入字典 100% 等价。 |
| **4. 工作区全路径 `os.lstat` 封闭** | `config`、`source`、`--from` 与所有 `target.output` 词法上严格封闭于 `project_root` 内且两两无碰撞，并逐级通过 `os.lstat` 阻断符号链接/重解析点越界逃逸。 |
| **5. Unified Diff 字面量与缩进零损** | `--diff` 完整保留 `- item` 无序列表上下文行的前导空格前缀（绝不退化为删除行），并原样输出 `[bold]x[/bold]`、`[/]`、`[link](README.md)`、`\[TODO]` 等方括号字面量。 |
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

## 发布前验证

<img src="assets/badges.zh-CN.svg" height="22" alt="rulesync 0.1.0 · Python · PyYAML · Ruff">

在独立环境中，从干净的仓库根目录运行。完整平台组合见 [CI 配置](.github/workflows/ci.yml)。

```bash
python -m pip install ".[dev]" build "ruff==0.17.8"
ruff check .
ruff format --check .
python -m pytest -v
python -m build
python tools/check_release.py dist
```

## 开源许可

本项目基于 [MIT License](LICENSE) 开源发布。
