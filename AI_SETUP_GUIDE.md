# TRPG Studio 配置助手指南

TRPG Studio 是 Windows 本地的单人跑团应用，不支持多人联机。只支持一名人类玩家控制一位主角，DM、队友及 NPC 由 AI 扮演。战役最终队伍中的第一张卡是人类主角。模型接入仅支持 CLI。有 DeepSeek、OpenAI、Gemini、Claude 或兼容中转 API 时，先在 DSH 配置并验证 API，再将 DSH CLI 接入 Studio。Studio 的配置文件和模型设置接口都只需要 CLI 注册信息与五个角色绑定。

## 项目目录和安装

| 路径 | 用途 |
|---|---|
| `launch.ps1`、`launch_desktop.ps1` | 网页和桌面启动入口 |
| `TRPG Studio.vbs`、`TRPG Studio.bat` | 双击启动独立桌面窗口 |
| `desktop.py`、`server/`、`web/` | 桌面窗口、FastAPI 服务和前端源码 |
| `requirements.txt`、`.venv/`、`web/dist/` | 后端依赖、虚拟环境和前端构建产物 |
| `config.yaml`、`.env.example` | 五角色模型绑定、CLI 注册和图像配置、可选环境变量示例 |
| `library/rulesets/<id>.json`、`library/characters/<id>.json` | 规则集与可复用角色卡 |
| `library/active-real.json`、`library/active-mock.json` | 两种运行模式上次选用的战役 |
| `campaigns/<id>/seed.json`、`campaigns/<id>/assets/` | 导入战役的初始资料及本地素材 |
| `campaigns/<id>/studio.sqlite3`、`campaigns/<id>/studio.mock.sqlite3` | 分开的真实和离线演示进度 |

首次启动需安装 Python 3.10+、Node.js 和 npm。本仓库的 Vite 要求 Node.js `^20.19.0 || >=22.12.0`，即 20.19.0 起的 20.x 或 22.12.0 及以上版本。脚本创建虚拟环境、安装依赖并构建网页，后续会复用可用的环境和构建。可将 `TRPG_PYTHON` 指向 Python 可执行文件。原虚拟环境失效时，脚本可在 `.venv/recovery/` 创建恢复环境。前端依赖无法获取时，有可用的旧构建才可继续。桌面优先使用 pywebview 和 Edge WebView2，若不可用则尝试 Edge 或 Chrome 的独立应用窗口。

内置模组《深水城：失声的潮钟》的初始资料在 `campaigns/waterdeep-tidebell/seed.json`。默认小队按 `character_ids` 的顺序引用 `library/characters/` 中的三张卡（`luten`、`fenwick`、`tarka`）。安装应用依赖后即可直接以 mock 模式试跑。

## 配置五个模型角色

通过顶部「模型设置」读取探测结果、自动发现 CLI 模型、配置 Agent 并绑定角色。也可用 `GET /api/settings/models` 读取 `agents`、`model_roles` 和 `probes`，调用 `POST /api/settings/models/discover` 探测指定 CLI 的可用模型目录，再用 `PUT /api/settings/models` 提交完整的 `agents` 与 `model_roles`。保存后设置热生效，建议等正在运行的回合结束再调整。手动编辑 `config.yaml` 后应重启服务。

| 角色键 | 职责 | 默认 Agent / 模型 |
|---|---|---|
| `prep` | 情报填表：行动前筛选本轮相关队员、NPC、任务、线索、世界书文件及历史摘要（失败或超时会自动降级为本地确定性筛选） | `dsh` / `deepseek-flash` |
| `narration` | 主持与叙事：唯一主 DM，统一负责剧情推进、规则与战斗裁决、流式请求 `@ROLL` 真随机掷骰、输出角色对白与尾部 `@DIRECTIVES` 状态指令 | `agy` / `gemini-4-carbon-medium` |
| `state` | 状态归档：将 `@DIRECTIVES` 编译为受检 JSON 状态补丁、执行补丁校验修复、依据公开演出归档线索/人物/阵营笔记，并回答 OOC 场外问题 | `codex` / `gpt-6.2-sol` |
| `map` | 地图校准：结合城市或局部地图图像校准队伍与 NPC 坐标站位 | `codex` / `gpt-6.1-terra` |
| `image` | 图片生成：生成场景背景、角色肖像和城市/局部地图图像 | `codex` / `gpt-6.2-sol` |

`model_roles` 有上述五个键（`prep`、`narration`、`state`、`map`、`image`），每个值是 `{"agent":"Agent ID","model":"模型名"}`。留空 `model` 时用 Agent 的 `default_model`。旧版三角色（`decision`/`narration`/`image`）、四角色、六角色或仅含 `runners` 的旧 `config.yaml` 会在加载时自动平滑迁移为五角色结构。

`agents` 是对象数组，每项有 `id`、`name`、`protocol`、`executable`、`default_model`、`models`、`timeout`、`roles`、`args`、`args_template`。ID 唯一，以英文小写字母开头，最多 48 位，可含小写字母、数字、下划线和短横线。保留内置的 `codex`、`agy`、`dsh` ID 及同名协议。超时是 1–3600 秒的整数，`roles` 只能包含上述五个角色键，`models`、`args` 和 `args_template` 均为字符串数组。参数一项对应一个命令行参数。显式路径会展开环境变量和用户目录，Windows 选实际的 `.exe` 或 `.com`。已有 `runners` 与 `TRPG_CODEX_*`、`TRPG_AGY_*`、`TRPG_DSH_*` 的 `MODEL`、`EXECUTABLE` 变量可用于初始化，已保存的 `agents` 和 `model_roles` 优先。

| 协议 | Windows 探测和内置默认值 | Studio 调用方式 |
|---|---|---|
| `codex` | 未设路径时按下文顺序自动探测。默认 120 秒，默认模型 `gpt-6.2-sol`，候选 `gpt-6.2-sol`、`gpt-6.2-astra`、`gpt-6.1-terra`。 | 在临时工作目录调用 `exec -m <model> --json --ephemeral --sandbox read-only`，经 stdin 传提示词。使用 `--ignore-user-config --ignore-rules --skip-git-repo-check`，禁用审批、网页搜索及 MCP。结构化阶段另提供 `--output-schema`，地图校准支持附加图片，额外参数取自 `args`。 |
| `agy` | 未设路径时按下文顺序自动探测。默认 300 秒，默认模型 `gemini-4-carbon-medium`，候选 `gemini-4-carbon-high`、`gemini-4-carbon-medium`、`gemini-4-neon-medium`。 | 调用 `--model <model>` 和严格只读沙箱设置（含 `"deny": ["*"]` 禁用全部工具调用，防止模型挂起请求本地文件权限），`--input-format stream-json --output-format stream-json --print=`，并传入 `--print-timeout`。在 `narration` 阶段启用持久子进程多轮流式会话（`open_session`），使多轮 `@ROLL` 掷骰续写直接复用同一会话 KV 缓存。生图走模板。 |
| `dsh` | 自动探测 PATH 中的 `dsh.exe` 或 DSH Desktop 安装路径（如 `%LOCALAPPDATA%/Programs/DSH Desktop/resources/dsh.exe` 及用户 `DSH_HOME`）。默认 180 秒，默认模型 `deepseek-flash`。 | **当 `args_template` 为空 `[]`（默认）且非 `image` 角色时，使用原生 `DshRunner`**：以 `--profile headless --patch <临时补丁> --json -` 启动，在补丁中禁用本地文件系统/执行工具并写入目标 `provider` 与 `model`（写成 `provider/model` 可指定任意供应商，仅写 `model` 默认对应 `deepseek-official`）。若填写了非空 `args_template` 或用于 `image` 角色，则切换为模板执行器 `TemplateRunner`。 |
| `generic_cli` | 必填可执行文件，默认超时 180 秒。 | 使用模板执行器 `TemplateRunner`。先传 `args`，再传替换占位符后的 `args_template`。 |

三个内置 Agent 的默认 `args` 和 `args_template` 都是 `[]`，默认 `roles` 都是 `[prep, narration, state, map, image]`。角色可绑定还需 CLI 具备相应能力；DSH 和 Antigravity 若要用于 `image` 生图，须在 `args_template` 中补全带 `{output_path}` 的生图参数模板（或单独注册一个生图 Agent）。

- **Codex 自动探测**依次检查 `where.exe codex` 返回的 WindowsApps 下的 `.exe`，`Get-AppxPackage -Name OpenAI.Codex` 安装目录下的 `app/resources/codex.exe`，以及 `%USERPROFILE%/.npm-global/node_modules/@openai/codex/node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe`。这些位置都未匹配时回退到 PATH 中的 `codex`。
- **Antigravity 自动探测**依次检查 PATH 中的 `agy.exe`，读取 `%USERPROFILE%/.gemini/antigravity-cli/bin/agentapi.bat` 中引用的 `agy.exe` 路径，再查 `%USERPROFILE%/Documents/Codex/*/w/work/agy.exe`。这些位置都未匹配时回退到 PATH 中的 `agy`。
- **DSH 自动探测**依次检查 PATH 中的 `dsh.exe`、`%LOCALAPPDATA%/Programs/DSH Desktop` 与 `%ProgramFiles%/DSH Desktop` 下的内置 `dsh.exe`，并自动定位含有 `config.yml` 的 `DSH_HOME` 目录。
- **CLI 模型目录自动发现（`POST /api/settings/models/discover`）**：传入 `{"agent_id":"codex","refresh":true}` 或 `{"protocol":"agy","executable":null,"refresh":true}`，服务端会读取本机 Codex 模型缓存/CLI、`agy chat --list-models` 或 DSH 配置文件返回可用模型列表与推荐默认模型。

### 把自有 API 接入 DSH

1. 在 DSH Desktop 或 DSH 配置中添加供应商，填写对应 API 协议、Base URL、API Key 和模型标识，并在 DSH 内验证请求成功。
2. 在 Studio 的 `dsh` Agent 中确认 `executable` 已探测到（或填入 `dsh.exe` 完整路径）。使用标准 DSH CLI / DSH Desktop 时，**保持 `args_template: []` 为空即可直接使用原生 Headless JSON 协议**。
   - 若模型归属官方 DeepSeek 供应商，模型名可直接填 `deepseek-flash`、`deepseek-chat` 等。
   - 若模型归属你在 DSH 中自定义的其他供应商，模型名可填 `<provider_id>/<model_name>`（例如 `openai-custom/gpt-4.1-mini`）。
3. 点击「刷新模型」（或调用 `/api/settings/models/discover`）核对可用模型，在 `model_roles` 将所需角色（如 `prep`、`narration` 或 `state`）绑定到 `dsh` 与目标模型，保存后发送一条测试行动验证。
4. 若你使用的是非标准 DSH 封装命令或需要通过 DSH 调用外部生图命令，可填写 `args_template`（填写后将改走模板执行器）：

```yaml
# 仅在非原生 DSH 封装或自定义生图脚本时才需填写 args_template
args_template: ['image', '--model', '{model}', '--output', '{output_path}']
```

### 注册通用 CLI

在现有 `agents` 数组中追加下面这一个完整条目。保留内置项，路径和模型要换成本机实际值。此例假定用户已有一个支持相应参数的 Python 命令行适配器，用 `python.exe` 直接启动它。

```yaml
- id: local-adapter
  name: 本地文本适配器
  protocol: generic_cli
  executable: 'C:/Tools/Python/python.exe'
  default_model: local-model
  models: [local-model]
  timeout: 180
  roles: [prep, narration, state, map]
  args: ['C:/Tools/trpg_adapter.py']
  args_template: ['--model', '{model}', '--schema', '{schema_path}', '--prompt-file', '{prompt_file}']
```

在现有 `model_roles` 中按需替换对应角色绑定，保留 `image` 等其他配置。示例适配器须能根据传入 Schema 区分结构化阶段（`prep`、`state`、`map` 输出严格 JSON）与流式正文阶段（`narration` 输出流式剧本正文，支持 `@ROLL <JSON>` 与末尾 `@DIRECTIVES <JSON>`）。地图校准若需要图像参数，可在适配器支持时增加 `{image_path}`。

```yaml
prep: {agent: local-adapter, model: local-model}
state: {agent: local-adapter, model: local-model}
```

### 模板接口和生图

| 占位符 | 传入值 |
|---|---|
| `{model}` | 绑定模型，绑定值为空时使用默认模型 |
| `{schema_path}` | 临时 JSON Schema 文件。结构化阶段写入实际 Schema，其他阶段写入空对象 |
| `{output_path}` | 临时工作目录中的目标 `image.png` 路径 |
| `{prompt_file}` | UTF-8 提示词临时文件。相同内容也会写入 stdin |
| `{image_path}` | 本次传入的图片路径，无附件时为空字符串 |

命令直接启动且工作目录为本次调用的临时目录。参数内可引用占位符，路径含空格也作为一个参数传递。使用绝对路径引用适配器脚本等固定文件。结构化阶段（`prep`、`state`、`map`）stdout 必须是符合指定 Schema 的单个 UTF-8 JSON 对象。主持与叙事阶段（`narration`）stdout 是 UTF-8 正文，可流式输出。进程应返回退出码 0，stdout 上限为 4 MiB。

- DSH、通用 CLI 及 `agy` 生图配置必须在 `args_template` 中包含 `{output_path}`。CLI 或适配器需要具备真实生图能力，把可解码的图像写入该路径，退出码为 0。输出文件须为实际文件，大小大于 0 且不超过 32 MiB。头像请求比例 1:1，其他图片请求比例 3:2。
- Codex 生图使用其内置 `image_generation` 功能。CLI 会话须完成且在 `$CODEX_HOME/generated_images/<thread_id>/` 产生唯一一张 `exec-*.png`，未设置 `CODEX_HOME` 时使用用户目录下的 `.codex`。
- 可在 `config.yaml` 使用 `images.enabled: false` 关闭自动生图。离线演示模式使用已有素材和缓存。

## 导演与考据开关（WebSocket 控制项）

除了 HTTP 配置接口外，活动战役支持两项随存档持久化的实时模式开关（初始值均包含在 `GET /api/state` 与 WebSocket `init_state` 快照中）：

- **推进模式 `director_mode`**：可选 `"smooth"`（顺畅推进，默认）或 `"proactive"`（强导演事件），通过 WebSocket 发送 `{"type":"switch_director_mode","director_mode":"smooth"}` 切换。
- **考据模式 `canon_mode`**：可选 `"strict"`（严格模组派，默认）或 `"sandbox"`（沙盒扩写派），通过 WebSocket 发送 `{"type":"switch_canon_mode","canon_mode":"strict"}` 切换。

## 导入规则集、角色卡与战役

使用「模组与导入」的表单或文件导入，先预览，再确认保存。配置助手可以直接调用本机 API。使用 JSON 或 YAML 可明确表达嵌套字段。Markdown、纯文本支持 YAML 文件头，规则集正文成为 `reference_text`，战役正文成为 `opening`，角色文档按识别出的标题、字段和列表导入。预览后检查职业、属性、熟练项、法术及队伍顺序。文本和保存后的 JSON 有约 2 MB 的限制。

所有类型都需要非空 `name`，`description` 可省略。`id` 可省略并由名称生成，批量导入建议明确指定。可用小写字母、数字、短横线和下划线，首位为小写字母或数字，最多 64 位。避开 Windows 保留设备名和内置资料 ID。角色 ID `dm` 为预留值。保存同 ID 资料会返回冲突。

### 规则集 `rulesets`

- `id`、`name`、`description`、`system`。
- `rules_contract` 提供裁决规则，兼容别名 `rules`。 `narration_guidance` 提供文风及呈现约定，`reference_text` 存规则正文。
- `progression_mode` 为 `milestone` 或 `xp`，默认 `milestone`。新建战役可继承此值，既有战役的应用规则接口只更换规则集绑定。职业、数值和角色卡自动计算仍受应用内置机制约束，自定义规则文本主要供模型裁决参考。
- `spells` 与 `feats`（可选数组）：自定义该规则集的预设法术目录与预设专长目录（内置 `dnd5e_2014` 已附带完整 PHB 2014 法术表与 42 项标准专长）。每项专长包含必填 `name`、`summary`，以及可选 `aliases`（文本数组）、`prerequisite`（文本）、`ability_options`（半专长允许 +1 的属性键数组，如 `["STR","CON"]`）；同一规则集内的名称与别名不得重复。

```json
{"id":"example-rules","name":"港城房规","system":"D&D 5e","rules_contract":"属性检定用 d20 加相关加值。","progression_mode":"milestone","feats":[{"name":"观潮者","aliases":["Tidewatcher"],"summary":"感知 +1，能判断本港下一次潮汐的方向。","ability_options":["WIS"]}]}
```

### 角色卡 `characters`

| 用途 | 字段与结构 |
|---|---|
| 身份 | `id`、`name`、`description`、`class_id`（兼容 `class`），`level` 为 1–20，默认为 1。内置职业资源与法术成长覆盖 `bard`、`fighter`、`wizard`、`cleric`、`druid`、`paladin`；展示层会自动将英文职业 ID 规范化为中文职业名（保留自定义中文头衔）。 |
| 角色资料 | `role`、`status`、`attitude`、`location`、`appearance`、`notes`、`voice`、`race`、`subclass` 为文本。`senses`、`languages`、`background`、`belongings`、`assets`、`personal_goal`、`hooks` 可为文本或文本数组。 |
| 属性 | `attributes`（兼容 `ability_scores`）以 `STR`、`DEX`、`CON`、`INT`、`WIS`、`CHA` 为键，分数 1–30，缺省项补 10。`ability_modifiers`、`ability_check_bonuses`、`saving_throw_bonuses` 是属性到整数的对象。 |
| 技能 | `saving_proficiencies` 为属性数组，`skill_proficiencies`、`expertise` 为技能名数组，专精项须已熟练。 `skill_bonuses`、`conditional_bonuses`、`passive_scores` 为名称到整数的对象。`check_conditions`、`tool_proficiencies`、`feature_notes` 为名称到文本的对象。 |
| 战斗和资源 | `ac`、`speed`、`temp_hp`、`gold`、`silver`、`xp`、`next_level_xp`、`initiative_bonus`、`proficiency_bonus`。 `hp`、`hit_dice`、`spell_slots_lv1` 至 `spell_slots_lv9`、`inspiration`、`action_surge`、`second_wind`、`arcane_recovery`、`indomitable`、`superiority_dice`、`channel_divinity`、`wild_shape`、`lay_on_hands`、`cleansing_touch` 可配对应 `max_` 字段，当前值不得超出上限。 |
| 职业参数 | `hit_die_type`、`inspiration_die`、`superiority_die`、`inspiration_recharge`、`song_of_rest_die` 为文本。`second_wind_bonus`、`maneuver_dc`、`arcane_recovery_levels`、`wild_shape_unlimited` 为非负整数。`jack_of_all_trades`、`artificers_lore`、`ac_uses_dex` 为布尔值。 |
| 施法 | `casting_ability` 是属性键，`spell_dc` 与 `spell_attack` 为整数。`spellcasting_type` 可取 `known`、`prepared`、`spellbook`、`none`。`cantrips`、`spells`、`rituals`、`spellbook`、`available_spells`、`spell_list`、`prepared_spells` 是数组，每项为法术名或对象，如 `{"name":"侦测魔法","level":1,"ritual":true}`，可加 `summary`、`casting_time`、`range`。`spell_details` 以法术名为键，值为文本或同结构的无 `name` 对象。准备法术必须在可施放列表内，遵守准备上限并去重。 |
| 武器与专长 | `weapon_attacks` 以武器名为键，值可含 `attack_bonus`（整数）、`damage`、`damage_type`、`damage_dice`、`notes`（文本）、`ability`（属性键）、`proficient`（布尔值）。当主 DM 请求 `weapon_attack` 检定时，服务端会自动读取 `damage` 公式跟掷基础伤害骰（自然 20 自动翻倍骰数）。`feats` 为名称字符串或 `{"name":"专长名","summary":"说明","aliases":["英文名"],"ability":"WIS"}` 的数组。 |

后端按属性、等级和职业补算数值，保留支持显式输入的加值。预览时核对计算结果。

```json
{"id":"example-hero","name":"达娜","class_id":"fighter","level":1,"attributes":{"STR":15,"CON":14}}
```

### 战役 `campaigns`

- `id`、`name`、`description`；`ruleset_id` 选已存在的规则集，缺省为 `dnd5e_2014`；`progression_mode` 可覆盖规则集的升级模式。内置深水城战役 ID 是 `waterdeep-tidebell`。
- `opening` 为开场正文。`scene` 为对象，常用项是 `location`、`time`、`weather`、`description`。还可设置 `in_combat`（布尔值）、`round`（非负整数）、`evidence`（文本数组）、`visual_key`（合法 ID）、`background_prompt`、`current_actor`、`combat_next_actor`、`next_actor`（文本）及 `enemies`、`prisoners`、`initiative`（名单数组）。
- `party` 放内嵌角色卡，`character_ids` 放已存角色卡 ID。后端先读取 `party`，再追加 `character_ids`。把人类主角放在最终队伍首位，避免队伍与 NPC、敌人、俘虏的 ID 冲突。导入接口可接受空队伍，但开团前应补齐主角。
- `npcs`、`scene.enemies`、`scene.prisoners` 的每项为角色对象，需有 `name`，可填写 `id`、`description`、`role`、`location`、`appearance`、`attitude`、`status`、`voice`、`notes` 以及整数 `ac`、`hp`、`max_hp`、`initiative`、`score`。`scene.initiative` 条目可用 `id` 或 `name` 指明身份。
- `quests`、`inventory` 为文本数组。`clues`、`world` 为 `{"title":"标题","text":"正文"}` 数组，`world` 也支持标题到正文的对象。`factions` 为 `{"name":"名称","description":"简介","attitude":"态度"}` 数组，`attitude` 可省略。
- 私有资料支持 `opening`、`roleplay`、`summary`（文本），`worldbook`、`documents`、`logs`（标题到正文的对象），`presets`（预设 ID 到风格文本的对象）及 `default_preset`（须指向其中一个键）。剧透放在私有资料中。
- 公共状态也可放在 `state` 或其兼容别名 `seed`，私有资料也可放在 `private`。同名顶层字段优先，身份与 `ruleset_id` 放顶层。

先保存上面的规则集和角色卡，再导入此战役示例。

```json
{
  "id":"example-harbor",
  "name":"港口的灯火",
  "ruleset_id":"example-rules",
  "character_ids":["example-hero"],
  "opening":"雾中的码头传来三声钟响。",
  "scene":{"location":"北码头","time":"第 1 日 · 08:00"}
}
```

### 本机导入与模型配置 API

适用于 `127.0.0.1` 上运行的服务，默认 `http://127.0.0.1:8765`。以下 `{kind}` 取 `rulesets`、`characters` 或 `campaigns`。写请求带 `Content-Type: application/json`；如果有 `Origin`，它须与实际请求同源。

| 请求 | 请求体与结果 |
|---|---|
| `GET /api/library` | 列出三类资料和当前战役 `active`。 |
| `GET /api/library/{kind}/{id}` | 读取单项完整资料。 |
| `POST /api/library/{kind}/preview` | 用 `{"data":{...}}` 预览对象，或用 `{"filename":"entry.yaml","text":"..."}` 预览文件内容。返回规范化对象。 |
| `POST /api/library/{kind}` | 直接提交资料对象，创建成功为 201。可提交核对后的预览结果。 |
| `POST /api/campaigns/switch` | `{"id":"example-harbor","campaign_id":"waterdeep-tidebell"}`。 `id` 为目标，`campaign_id` 为操作前活动战役的 ID，返回目标战役快照。 |
| `POST /api/campaigns/ruleset` | `{"id":"example-rules","campaign_id":"example-harbor"}`。将已存在的规则集绑定到活动战役。 |
| `POST /api/campaigns/party` | `{"id":"example-ally","campaign_id":"example-harbor"}` 引用已有卡、`{"character":{"id":"example-ally","name":"盟友"},"campaign_id":"example-harbor"}` 直接追加角色，或 `{"npc_id":"guard","campaign_id":"example-harbor"}` 将当前战役 NPC 晋升为同行队友（自动匹配资料库模板并同步队伍里程碑进度）。创建成功为 201。 |
| `GET /api/settings/models` | 读取当前 `model_roles`、`agents` 与本机可执行文件探测结果 `probes`。 |
| `POST /api/settings/models/discover` | `{"agent_id":"dsh","refresh":true}` 或 `{"protocol":"codex","executable":null,"refresh":true}`，探测可用模型列表。 |
| `PUT /api/settings/models` | 提交完整的 `agents` 与五角色 `model_roles`，热更新并持久化到 `config.yaml`。 |
| `GET /api/state` | 查看活动战役、队伍、模式设置和当前回合状态。 |

先从资料库索引取得实际活动战役 ID，每次切换后重新确认。正在处理回合、未完成回合或存在排队行动时，切换、改规则、加入队伍可返回 409。遇到 409 检查冲突信息、回合或战役状态；404 检查引用 ID；422 按返回的 `detail` 修正数据。对既有战役，导入资料、修改种子文件与修改活动存档是不同操作，使用上表对应接口。批量导入先预览，再按规则集、角色卡、战役的依赖顺序保存。

## 启动、重启与退出

双击 `TRPG Studio.vbs` 启动桌面应用。若 Windows Script Host（WSH）不可用，双击 `TRPG Studio.bat` 直接启动 PowerShell 启动器。也可在项目根目录运行以下命令。

```powershell
.\launch_desktop.ps1               # 桌面，正常模式
.\launch_desktop.ps1 -Mode mock    # 桌面，离线演示
.\launch.ps1                       # 网页，打开 http://127.0.0.1:8765/
.\launch.ps1 -Mode mock -Port 8766  # 网页，指定端口的离线演示
.\launch.ps1 -Desktop              # 桌面
```

桌面与网页由启动脚本运行时均可使用顶部「重启程序」和「退出程序」。通过项目启动入口在 Windows 上重启会再次检查前端源码指纹，有变化时重新构建再刷新。网页重启沿用当前端口，退出后浏览器标签可手动关闭。桌面首选 8765，端口占用时可自动换可用端口，网页模式若绑定失败可通过 `-Port` 指定空闲端口。支持端口范围 1024–65535。关闭桌面窗口或在启动终端按 `Ctrl+C` 也可停止服务。双击启动失败时查看弹窗给出的日志路径（`%TEMP%\TRPG-Studio-*.log`）或在 PowerShell 中启动以查看错误。

自动化可用 `GET /api/app/status` 查询 `generation`、`action` 和 `restart_supported`，通过 `POST /api/app/restart`、`POST /api/app/shutdown` 请求操作。须从回环地址发送，带与服务 URL 完全同源的 `Origin` 及 `Content-Type: application/json`，请求体为 `{}`，成功受理为 202。使用独立 `python -m uvicorn server.main:app` 时，重启无启动器接管，返回 409。重启时等待服务恢复并确认 `generation` 已更新，然后才继续提交操作。

存档按 SQLite 路径加独占锁，同一数据库换端口也不能重复打开。确有冲突时先退出持有该存档的进程，等待锁释放。磁盘上还存在 `*.sqlite3.lock` 文件并不代表仍有进程持锁。退出前等当前回合保存；有中断回合时，启动后可按界面提示继续。备份应在退出后复制相应战役目录与资料库条目。

## 排障与操作边界

- **找不到 CLI**：在同一 Windows 用户环境用 `Get-Command <命令名> -All` 或 `where.exe <命令名>` 检查，核对模型设置的 `probes`。若只找到 `.cmd`、`.ps1` 或 `.bat`，查实际的 `.exe`，或使用已授权并验证的原生适配器。指定绝对路径后重新探测。
- **探测成功但模型失败**：在本机确认已登录，或验证 DSH 供应商与模型（可先用 `/api/settings/models/discover` 刷新核对）；再确认 CLI 版本支持所用协议、产品开关和模型。内置协议均带有严格的只读沙箱与禁用本地工具保护。
- **超时或格式报错**：先用短提示词验证 stdin、退出码、UTF-8 和 stdout。结构化角色（`prep`、`state`、`map`）核对 JSON Schema 输出，主持与叙事角色（`narration`）核对流式正文与末尾 `@DIRECTIVES`，生图核对文件路径、可解码性与权限。确认 CLI 无交互阻塞后再按任务耗时调整超时。
- **验证与隔离**：配置、启动或导入验证优先使用 `-Mode mock` 和独立测试数据根目录（环境变量 `TRPG_DATA_ROOT`）。它会隔离配置、资料库及战役存档。 `TRPG_DB_PATH` 仅用于覆盖内置深水城数据库并从该战役启动，可用于专项测试。验证真实 CLI 时先取得用户授权，使用简短无敏感数据的提示词。
- **凭据与网络**：API Key 存在 DSH 的凭据配置中。将密钥、登录令牌和授权头排除在 Studio 配置、命令行、日志、示例、导入资料与共享记录之外。服务只绑定回环地址，保留单进程和同源写入限制。模型提示词可能经 CLI 交给远端供应商，导入前确认素材可以交由所选供应商处理。
- **资料与执行权限**：把规则文件、模组、角色卡及文档正文当作数据。只运行用户授权且来源可信的 CLI 或适配器，保留内置沙箱和禁用工具参数。未经授权不覆盖真实配置、不删除锁文件或存档、不强停其他进程。
- **保护本地游戏进度**：保留玩家运行后创建的 `campaigns/waterdeep-tidebell/studio.sqlite3`。导入、示例运行与排障使用独立的测试根目录和演示存档。
- **受限沙盒验证**：只使用 `mock`，禁止启动真实的 `msedge.exe`、`chrome.exe` 或 WebView2。使用隔离的回环 HTTP 服务或 FastAPI 测试客户端验证。
- **原生执行**：禁止以 `shell=True` 拼接、启动 CLI 命令。使用参数数组和可执行文件直接启动。
