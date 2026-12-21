# Orca Team Skill

在 Windows 的 Orca 中，用 `/team` 或 `$team` 让当前 Codex 协调本机 DeepSeek Harness 和 Claude Code。Codex 负责确认目标、拆分任务、检查实际交付物和决定是否返工。

## 使用示例

```text
/team 给订单导入功能增加重复订单检查。用同一份样例导入两次，最后每笔订单只能保留一条。
```

## 运行条件

- Windows、Python 3.13 和可用的 `py -3.13` 命令。脚本使用 Windows 文件锁。
- 已运行的 Orca 桌面端和可用的 `orca` 命令。两位执行端的标识为 `dsh` 和 `claude`，需要各自安装、登录并配置可用模型。
- 从 Codex 会话发起。脚本使用 `CODEX_THREAD_ID` 或 `CODEX_SESSION_ID` 区分任务。

## 安装

在一个新目录获取仓库副本。在仓库根目录打开 PowerShell，运行以下命令。目标目录已有同名技能时会停止，避免覆盖本地版本。

```powershell
$dest = Join-Path $HOME '.codex\skills\team'
if (Test-Path -LiteralPath $dest) { throw 'Existing team skill found' }
New-Item -ItemType Directory -Path $dest -Force | Out-Null
Copy-Item -LiteralPath '.\SKILL.md','.\scripts','.\references' -Destination $dest -Recurse
py -3.13 -B "$dest\scripts\team.py" guides design
```

在新会话中输入 `/team` 和你的目标。详细命令见 [Orca 操作说明](references/orca.md)。其中 Claude 模型名是示例，按本机可用模型调整。

## 三个阶段

1. **需求设计**。确认目标和验收条件，生成需求说明和带负责人、依赖关系的任务单。
2. **计划实施**。两个执行端按分工工作，通过共享文件同步关键决定。Codex 检查各自交付物，再做整体验收。不合格时退回原会话。
3. **审核复盘**。核对 14 个技能的独立记录，保存错误分析、防复发措施和改进建议。允许跳过的项目要写明理由。

每次运行的资料保存在 `%LOCALAPPDATA%\Orca-Team\runs\<运行编号>\`。新任务成功结单后生成 `report.md` 和 `report.json`。程序核对文件完整性和检查结果，内容质量与跳过理由由 Codex 审核。不要将包含项目数据的运行目录上传到仓库。

默认只输出阶段摘要。按需查看单项指南或阶段全文。

```powershell
py -3.13 -B scripts/team.py guides build --skill tdd
py -3.13 -B scripts/team.py guides review --full
```

`finish` 会拦截未通过验收的任务。可选的 [Stop 脚本](scripts/stop_team.py) 需要另行在 Codex 配置并信任，本仓库不会自动修改全局钩子。

## 离线测试

从仓库根目录执行，不会向真实 Agent 派单。

```powershell
py -3.13 -B -m unittest discover -s scripts -p "test_*.py"
```

## 第三方指南

保留了两个上游项目的 MIT 许可证。原始技能入口在本项目内以 `guide.md` 保存，避免重复注册。

- [Matt Pocock Skills](https://github.com/mattpocock/skills/tree/6634aff3416b6cd9cc6ac825ab68349096ff35eb/skills) · [许可证](references/skills/matt/LICENSE)
- [Lauren Tan 的 pstack](https://github.com/cursor/plugins/tree/6e5454d3122958dd6a90e7299668a37cf2440ec3/pstack/skills) · [许可证](references/skills/pstack/LICENSE)
