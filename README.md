# Conversation Title Normalizer

将 WorkBuddy 左侧栏里凌乱的历史会话标题，统一整理为：

```text
YYYYMMDD｜类型｜主题
20261128｜功能｜会话标题批量改名 skill
20261109｜修复｜订单支付超时
```

一个 WorkBuddy 专用 Skill。它批量发现历史会话、生成改名提案、在你确认后逐条改名，并支持回读校验与精确回滚。

## 前置条件

- **WorkBuddy Desktop**（Windows / macOS），且已启用本 Skill
- 会话存储在 WorkBuddy 默认位置（`~/.workbuddy/`）
- 4 个脚本只依赖 Python 3 标准库，无需 `pip install`

> 这个 Skill **依赖 WorkBuddy 专有能力**：本地会话库 `~/.workbuddy/workbuddy.db`、transcript `~/.workbuddy/projects/<cwd>/<session-id>.jsonl`，以及内置工具 `workbuddy_app_set_conversation_title`。其他 Agent 产品（Claude Code / Cursor 等）没有这些，因此**无法直接复用改名流程**——脚本可用于生成提案，改名需自行适配。

## 它能做什么

1. **发现**：只读扫描本地会话库，并提取每条会话的首条用户消息作为语义上下文
2. **提案**：确定性生成初版标题（分类词表 + 主题清洗 + 格式校验 + 重复检测），标出需人工复核的条目
3. **确认**：把提案表交给你审阅，未确认不执行任何改名
4. **执行**：逐条调用 WorkBuddy 标题工具，每批 ≤10 条，结构化记录结果
5. **校验**：回读数据库确认 89/89 匹配
6. **回滚**：从执行日志生成回滚 payload，可按 ID 精确还原

## 数据流与安全

| 环节 | 读什么 | 写什么 |
|------|--------|--------|
| `list_sessions.py` | `workbuddy.db`（SQLite `mode=ro`）、transcript jsonl | 仅 stdout JSON |
| `propose_titles.py` | 上一步的 JSON | 提案 JSON |
| 改名工具 | `conversationId` + 新标题 | 仅改会话标题 |
| `record_execution.py` | 工具返回结果 | 本地执行日志 JSON |
| `rollback.py` | 执行日志 | 回滚 payload JSON |

**不联网、不上传、不写数据库、不读取会话正文**（只取首条用户消息用于主题推断）。所有写操作都走 WorkBuddy 内置的标题工具，不直接碰数据库。

## 自动规范化（可选）

配好 `SessionStart` hook 后，**每个新会话**创建时会自动触发标题规范化，无需手动说「改标题」。

原理：hook 读取新会话的首条用户消息和创建时间，注入一条上下文指令；Agent 在首轮读到后自己调用标题工具改名。Hook 不猜标题、不直接改库。

### 一键配置（推荐）

```bash
python scripts/install_hook.py --check      # 检查是否已安装
python scripts/install_hook.py --install    # 安装（用户级，所有项目生效）
python scripts/install_hook.py --uninstall  # 卸载（只删本 skill 的 hook）
python scripts/install_hook.py --install --scope project   # 仅当前项目
```

脚本幂等，重复执行不会产生重复条目，卸载时保留其他 hook。配置完成后需重启 WorkBuddy。

### 手动配置

在 `~/.codebuddy/settings.json`（用户级，所有项目生效）或 `<workspace>/.codebuddy/settings.json`（项目级）加入：

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup",
        "hooks": [
          {
            "type": "command",
            "command": "python \"/absolute/path/to/conversation-title-normalizer/scripts/session_start_hook.py\"",
            "timeout": 30
          }
        ]
      }
    ]
  }
}
```

`SessionStart` 每个新会话只触发一次；无 transcript 或非 SessionStart 事件时脚本静默放行。想停用，删掉这段配置即可，不影响 Skill 本身。

## 用法

加载 Skill 后，在对话里说：

```text
把历史会话标题规范化
改会话标题：近 30 天
重命名这些会话：<贴 ID 列表>
```

Agent 会先给出提案表，**你确认后才执行改名**。

### 脚本直调（进阶）

```bash
cd ~/.workbuddy/skills/conversation-title-normalizer/scripts

# 1. 发现全部会话（含首条用户消息）
python list_sessions.py > sessions.json

# 2. 生成初版提案
python propose_titles.py --input sessions.json --out proposals.json

# 3. 回读校验执行日志
python record_execution.py --log rename_log.json --verify

# 4. 生成回滚 payload
python rollback.py --log rename_log.json --all --out rollback.json
```

主要参数：

| 脚本 | 参数 | 说明 |
|------|------|------|
| `list_sessions.py` | `--days N` | 只看近 N 天 |
| | `--ids ID1,ID2` | 只看指定会话 |
| | `--keyword TEXT` | 按标题/cwd/首条消息过滤 |
| | `--tz-offset 8` | 日期时区，默认东八区 |
| | `--year` | 已废弃的空操作（现默认 8 位） |
| | `--no-transcript` | 跳过 transcript 提取，更快 |
| `propose_titles.py` | `--use-year` | 已废弃的空操作（现默认 8 位） |
| `record_execution.py` | `--pending` | 列出未完成条目，支持断点续传 |
| | `--verify` | 回读数据库校验 |
| `rollback.py` | `--ids` / `--all` | 按 ID 或全量回滚 |
| `install_hook.py` | `--check` | 检查自动规范化是否已开启 |
| | `--install` / `--uninstall` | 安装 / 卸载 SessionStart hook |
| | `--scope project` | 只作用于当前项目 |

## 其他平台（Claude Code / CodeBuddy / Trae / Kimi 等）

skill 文件可以被 14 个产品加载（askill 同步），但**数据源和改名能力是平台专有的**，需走适配层：

| 平台 | 会话数据源 | 改名能力 | 支持度 |
|------|-----------|---------|--------|
| WorkBuddy | `~/.workbuddy/workbuddy.db` | 内置标题工具 | 完整（发现/提案/改名/校验/回滚） |
| Claude Code | `~/.claude/projects/*/*.jsonl` | `/rename` 或写 `custom-title` entry | 完整（用适配脚本） |
| CodeBuddy | `~/.codebuddy/projects/*/*.jsonl` | 同 Claude Code 格式 | 完整（用适配脚本） |
| iFlow | `~/.iflow/projects/*/*.jsonl` | 待确认 | 提案 |
| Trae / Kimi / Qoder / Comate / AutoClaw | 各自私有格式 | 产品 UI | 需自定义适配器 |

### 用法一：跨产品发现 + 提案

```bash
# 自动探测本机所有已安装产品的 transcript
python scripts/list_sessions_universal.py --source auto --limit 50 > sessions.json

# WorkBuddy 用户可加 --db 读取真实标题（否则标题是首条消息推断的占位值）
python scripts/list_sessions_universal.py --source workbuddy \
  --db "$HOME/.workbuddy/workbuddy.db" > sessions.json

# 复用同一套提案逻辑
python scripts/propose_titles.py --input sessions.json --out proposals.json
```

输出和 `list_sessions.py` 同 schema，`title_is_heuristic: true` 表示标题非产品真实存储值。

### 用法二：改名

```bash
# 安全模式：只打印每个产品的具体操作命令，不写任何文件
python scripts/rename_session.py --input proposals.json --plan

# Claude Code / CodeBuddy：直接把 custom-title 写入 jsonl（自动备份，先关闭该会话）
python scripts/rename_session.py --input proposals.json --apply --source claude

# 单条改名
python scripts/rename_session.py --ids <session-id> --title "20261128｜研究｜标题" --apply --source claude
```

Claude Code 也可以用产品自带方式：`/rename <标题>`，或在 `/resume` 选择器里选中会话按 `Ctrl+R`。

**注意**：`--apply` 会追加 `custom-title` + `agent-name` 两条 entry 并备份原文件；目标会话正在被应用编辑时不要执行，避免被覆盖。其他产品（Trae / Kimi 等）用 `--plan` 看指引后手动改名。

## 类型词表

`修复` / `功能` / `运维` / `研究` / `财务` / `文档` / `学习` / `设计` / `生活` / `问答` / `其他`

冲突时按此顺序取第一个命中。财务有例外规则：标题同时出现财务实体（公司/股票/估值/DCF 等）与分析动词时，归财务而非研究。

## 已知限制

- **日期格式**：固定 8 位 `YYYYMMDD`，跨年无歧义。旧版 4 位标题需重写才能被识别为合规
- **重跑已规范化标题**：机械关键词规则会误判（「会话标题批量改名」被判成修复等），必须结合 transcript 做语义复核
- **transcript 依赖**：路径与格式随 WorkBuddy 版本变化，升级后若取不到 `first_user_message`，主题推断准确率会下降
- **标题笼统**：「重试请求」「继续执行」这类必须靠 transcript 或向你确认，不会臆造

## 开发

```bash
python -m unittest discover -s tests -v
askill verify conversation-title-normalizer
```

测试只依赖标准库（`unittest`，`pytest` 也能收集），全用合成 fixture，不含真实会话数据。

## License

MIT — 见 [LICENSE](LICENSE)。
