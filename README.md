# TRPG Studio 跑团模拟器

TRPG Studio **只支持单人跑团**。你扮演主角，AI 扮演地下城主（DM）、队友和其他人物。**只支持通过 CLI 接入 Agent**。如果想使用 API，先将 API 接入 DSH，再把本程序接入 DSH CLI。

## 运行环境要求

首次运行前，请先在本机准备好以下基础环境（启动脚本会自动创建虚拟环境并安装项目依赖，无需手动敲 `pip` / `npm` 命令）：

- **操作系统**：Windows 10 / 11（带 PowerShell 5.1 及以上）。
- **Python 3.10+**：安装时建议勾选「Add Python to PATH」（或通过环境变量 `TRPG_PYTHON` 指定 `python.exe` 路径）。
- **Node.js 18+ 与 npm**：用于首次启动或修改前端后自动编译网页界面。
- **桌面窗口组件（Windows 通常已内置）**：优先使用 Microsoft Edge WebView2（配合 `pywebview`）；若不可用则自动回退到本机 Edge 或 Chrome 的独立应用窗口。
- **CLI Agent（真实跑团需要，`-Mode mock` 离线演示不需要）**：至少安装并登录一个本机 CLI（如 Codex CLI、Antigravity CLI、或接入了你 API 的 DSH CLI）。

## 第一次上桌

- **让 AI 帮忙配置**。把 [AI_SETUP_GUIDE.md](AI_SETUP_GUIDE.md) 交给 Codex、Antigravity 或 Claude Code 等 AI 助手，让它配置 CLI 或 DSH，并导入你的规则、模组和人物卡。
- **自己手动配置**。按 [USER_GUIDE.md](USER_GUIDE.md) 准备 Python、Node.js 和 npm，双击 `TRPG Studio.vbs` 打开独立桌面窗口。在「模型设置」绑定 CLI Agent，在「模组与导入」添加规则、模组与角色卡。

《深水城：失声的潮钟》从春汛第一天的清晨开始。鱼市的潮钟响了两次，钟槌却还锁在墙上。你可以问守钟人借潮位册，也可以等渡船靠岸，看看水下的蓝线系着什么。开场、线索、人物和世界书都随仓库提供。

| 角色 | 在队伍中的位置 | 可以体验的功能 |
| --- | --- | --- |
| 露弦·桥音 | 半精灵吟游诗人，玩家主角 | 游说检定、已知法术、诗人激励 |
| 斐梧·铜刻 | 岩侏儒预言法师，仪表校准师 | 打开人物详情，在「法术与能力」管理已准备法术 |
| 塔珂·石梁 | 山地矮人战士，桥工 | 查看武器、回气与动作如潮，在「人物升级」预览第 3 级 |

三张 2 级示例卡也可在角色库中单独导入其他战役。职业与检定数据采用 [D&D 2014 基本规则](https://www.dndbeyond.com/sources/dnd/basic-rules-2014/classes)。

## 功能展示

![潮尺浮桥上的第一轮调查，含剧情、检定、队伍和地图](docs/screenshots/01-main-stage.png)

![斐梧的法术书与准备法术选择](docs/screenshots/02-prepare-spells.png)

![塔珂从二级升到三级的职业选项](docs/screenshots/03-level-up.png)

![规则集、模组和角色卡的导入中心](docs/screenshots/04-import-center.png)

![决策、叙事、生图角色与 CLI 预设](docs/screenshots/05-model-settings.png)

## 启动

双击 **TRPG Studio.vbs** 打开桌面窗口。如果 Windows Script Host 不可用，可以双击 **TRPG Studio.bat**。启动失败时，弹窗会显示日志路径，日志保存在 `%TEMP%` 下。也可用 PowerShell 指定模式或端口。

```powershell
# 桌面窗口，使用真实 CLI
.\launch_desktop.ps1

# 桌面离线模式，使用独立存档
.\launch_desktop.ps1 -Mode mock

# 网页模式，在浏览器打开 http://127.0.0.1:8765/
.\launch.ps1
```

启动脚本会准备 Python 虚拟环境、安装依赖并构建网页，然后复用已有依赖和最新构建。桌面启动优先使用 pywebview 和 Microsoft Edge WebView2。首次启动会尝试安装可选的 pywebview 依赖，如果安装或窗口初始化失败，则用 Edge 或 Chrome 打开独立应用窗口。加 `-Browser` 可直接使用这种窗口。桌面模式首选 `8765`，端口已占用时会自动分配可用端口。桌面和网页模式都可用 `-Port` 指定端口。

页面顶部可重启或退出程序。重启保留当前窗口和地址，服务恢复后页面自动刷新。退出会停止本地服务并释放存档锁，普通浏览器中的页面可手动关闭。关闭桌面窗口也会停止本地服务，网页模式还可在启动终端按 `Ctrl+C` 停止服务。

如果原虚拟环境引用的 Python 已被移除，启动脚本会在 `.venv/recovery` 创建恢复环境。可将 `TRPG_PYTHON` 设为可用的 Python 3.10 或更新版本的可执行文件路径。如果暂时无法安装前端依赖，启动脚本会提示并使用已有构建。

## 模组与导入

在顶部打开「模组与导入」管理规则集、玩家角色卡和战役。可上传 JSON、YAML、Markdown 或纯文本文件，预览识别结果后再确认保存。导入战役时可以选择规则集和队伍；导入的角色卡可在不同战役中复用，也可加入当前队伍。内置的深水城：失声的潮钟战役和 D&D 5e（2014）规则集可以直接使用。

规则集与角色卡分别保存到 `library/rulesets/` 和 `library/characters/`，导入战役资料保存在 `campaigns/<战役 ID>/seed.json`。每个战役单独保存 `studio.sqlite3`、`studio.mock.sqlite3` 和 `assets/`，真实与离线进度各自保存。关闭程序后可备份存档。顶部的 Markdown 导出包含当前状态和对话记录。

## 模型设置

在顶部打开「模型设置」，为规则裁决、剧情叙事和图片生成选择 CLI Agent 与模型。可查看 Codex、Antigravity 和 DSH 的可执行文件探测结果，也可注册自定义 CLI，配置路径、模型候选、超时、支持的角色和参数模板。在 `config.yaml` 中，`agents` 保存 CLI 注册信息，`model_roles` 保存角色绑定。已有 `runners` 配置可继续用于初始化。Windows 会优先探测已安装的 Codex 桌面版内置 CLI。首次配置的环境变量示例见 `.env.example`。

图片由「模型设置」中图片生成角色（`image`）绑定的 CLI Agent 生成，默认使用 Codex。可以关闭自动生图，并在需要时手动重绘。离线模式读取素材和缓存。

## 游戏进度

刷新页面后可以继续查看正在进行的回合。如果已受理的行动中断，在界面点击「重试」即可从已保存的骰点和裁决继续。存档期间可提交一个排队行动，它会在当前回合保存后自动开始。可以回档至指定回合，或重生成最新剧情回合的文笔。重生成复用原骰点与规则裁决，成功保存后替换原文。OOC 规则问答会进入记录并保留战役状态。

默认由 Antigravity（`gemini-4-carbon-medium`）执笔 IC 剧情，包括查看、搜查和普通检定。Codex（`gpt-6.2-sol`）默认负责规则、掷骰与硬数值结算，并在叙事后依据玩家看到的正文同步任务、线索、人物与现场。非战斗行动可以按实际叙事跨度校准耗时。OOC 问答以单条 DM 气泡显示，游戏时钟保持原值。

行动框旁的「推进模式」会随存档保存。「顺畅推进」为默认档，会把明确行动一步推完，由现场自然接出下一次互动。「强导演事件」还允许在平淡期引入与当前时间、地点和线索相关的来客、城中动静或派系风声。重写最新剧情回合会沿用已锁定的骰点与裁决，按当前文风和推进模式重写整轮正文。

```powershell
# 启动脚本完成依赖安装后运行后端测试
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
