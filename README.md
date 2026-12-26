# AnkiAuto

把讲义/笔记变成 Anki 卡片，一个科目一套规则。**零依赖**：Windows 上装好 Python 就能跑，不用 pip 装任何包。提供命令行和本地网页工作台两种入口。

```
ankiauto.cmd build notes.md --profile stem       →  物理_STEM.apkg
ankiauto.cmd build 马原.md  --profile politics   →  马原·思政.apkg
ankiauto.cmd build article.md --profile lang     →  article·Lang.apkg
```

## 版本

AnkiAuto 是一个仓库、一个产品版本。CLI 与 Web 只是同一快照的两个入口，不分别维护或打独立版本号：

| 标识 | 当前值 | 含义 |
|---|---|---|
| **AnkiAuto** | `v0.6.0` | 整个仓库/产品快照；CLI 与 Web 共用 |
| API | `v1` | 兼容标识：Web 页面与本地服务之间的接口协议，不是产品版本 |
| Cache | `v6` | 中间产物缓存格式，与产品版本无关 |

```bat
ankiauto.cmd --version       :: AnkiAuto v0.6.0 (CLI)
ankiauto.cmd web --version   :: AnkiAuto v0.6.0 (Web · API v1)
```

Web 启动时先打印 `AnkiAuto v0.6.0 · Local Web · API v1`；页面底部显示 `AnkiAuto v0.6.0 · Web · API v1`。`/api/health` 与 `/api/config` 都返回产品 `version` 和兼容标识 `api_version`。产品版本定义在 `src/ankiauto/version.py`；只有将来 CLI 与 Web 确实拆成独立仓库或独立安装包时，才需要重新考虑分开版本。

## 公开版本与私有数据

本仓库/公开源码归档是可直接解压运行的快照，只包含程序源码、通用提示词、三份短示例、离线测试和第三方依赖。**不包含**：

- 真实教材、题库或 PDF 的原文、抽取 Markdown 与任何上传附件；
- 从私人材料生成或本地试跑留下的 `.apkg` / `.csv` / 缓存文件；
- 个人 `ankiauto.toml`、`%APPDATA%\ankiauto\config.toml` 或任何 API 密钥/加密密钥文件；
- `.ankiauto/`、`.check/`、测试缓存、`__pycache__` 等本机运行或开发临时文件。

模型配置由使用者第一次按需填写或复制 `ankiauto.toml.example`；自己的配置、真实材料和生成的牌组保存在产品目录之外或由 `.gitignore` 明确排除。运行产物默认写入 `.ankiauto/` 与当前输出文件，不应提交到公开仓库。公开示例里的内容是通用学科示例，不含个人学习记录。

## 为什么零依赖

- HTTP 走标准库 `urllib`，任何 OpenAI 兼容接口都能接（DeepSeek / OpenRouter / Ollama / 自建网关）。
- `.apkg` 由 `src/ankiauto/apkg.py` 直接生成：zip + SQLite，Anki 本地导入即可（Anki 会自动升级旧版 schema）。
- PDF/DOCX 解析是可选增强，只有需要时才装 `markitdown`。

## 快速开始（Windows）

1. 确认有 Python 3.11+：`python -V`
2. 在这个目录里放好材料，例如 `notes.md`
3. 先看切块，不花钱：

```bat
ankiauto.cmd build notes.md --profile stem --dry-run
```

4. 配好模型和 key：

```bat
set ANKIAUTO_API_KEY=sk-...
ankiauto.cmd build notes.md --profile stem --base-url https://api.deepseek.com/v1 --model deepseek-chat
```

5. 生成 `notes·STEM.apkg`，双击导入 Anki。

想把它固化成默认配置：`ankiauto.cmd init --provider deepseek`，然后编辑 `%APPDATA%\ankiauto\config.toml`。
API key 建议只放环境变量，不要写进配置文件。

## 本地网页界面（GUI）

不想记命令时，直接双击 `ankiauto-gui.cmd`，或在项目目录运行：

```bat
ankiauto-gui.cmd
```

它会用已保存的 DPAPI 密钥启动本地服务（默认 `http://127.0.0.1:8765`，端口被占用自动顺延）并打开浏览器。也可以用 `ankiauto-gui.cmd --port 9000` 指定端口，`--no-browser` 只启动不弹窗口。没有保存过密钥时，可先 `ankiauto-key.cmd set`，或改用 `ankiauto.cmd web` 并设置环境变量。

页面流程：

页面采用四步向导，顶部步骤条会标出当前阶段；每一步只显示该阶段操作，完成后才进入下一步。

1. **材料与设置**：拖入或选择材料（可多选；支持 Markdown / TXT / PDF，DOCX/PPTX 等需 markitdown）。没有现成文件时可点内置的理 / 政 / 语示例。顶部 **「模型配置」** 可选择服务商、模型 ID、API Base URL、Temperature、请求超时和并发分块数；选择科目并按需填写牌组名、输出格式、分块大小、最多处理块数。
2. **检查切块**：点击「预览切块 · 下一步」才进入此步；只切块不调用模型、不花额度。确认实际标题/边界/字符数后，从这里发起计划或制卡；修改材料或分块设置会使旧预览失效。
3. **真实思政先人工选知识点**：点击生成后只运行第一阶段并生成临时 `知识计划.md` / `知识计划.json`；进入左右分栏的审核页，左侧逐条勾选真正要复习的知识点，右侧固定显示计划原文并可下载。再点 **「确认并生成卡片」**。只有被选中的知识点才进入制卡调用，未选中的以 `人工审核未选入本次制卡` 记录在最终学习地图。也可「全不选」或「放弃并重新开始」。理工、语言、离线演示和 CLI 仍一键直接生成。
4. **制卡与结果**：确认后进入阶段 2，进度页明确显示「正在生成卡片 · 阶段 2 / 2」；完成后进入结果页。思政真实卡片保留可选的 **「二次校验 / 调整」**；它只复核实际卡片措辞与质量，不负责挑选知识点。
选项说明：

- **离线演示（mock）**：不请求模型，用本地假数据验证整个流程；与真实生成的缓存分开存放，不会互相冒用。
- **忽略缓存**：强制重新调用模型；不勾选时相同材料、模型和提示词会命中 `./.ankiauto/cache/` 不再计费。
- **并发分块**：同时处理的独立分块数，1–8，默认 3。直接生成、真实 Web 思政的知识计划阶段、人工确认后的制卡阶段以及失败重试都复用同一并发上限（每个阶段最多同时请求 `concurrency` 块）；阶段之间仍会等待人工确认。并发执行时进度事件和结果仍按原分块顺序整理，缓存线程安全。
- **不限制每块卡片数量**：计划里有多少个真正值得学的知识点，就生成多少张卡；不再按每块 4 张截断，质量由筛选标准与确定性闸门把关。

### 模型配置

- 点击页面顶部「模型配置」打开设置面板：模型服务商（内置 DeepSeek / OpenAI / Gemini / OpenRouter / OpenCode Go / Ollama 预设）、模型 ID、API Base URL、Temperature、单次请求超时、并发分块。
- 切换服务商会自动填入该服务商的默认地址与模型，可手工覆盖；保存写入项目根目录的 `ankiauto.toml`，保留其他配置和注释，**下个新任务生效**，不会中断当前任务。
- **API 密钥不进网页配置**：页面只显示服务端是否已检测到密钥及对应环境变量名，不读取、不显示、不接收密钥，也不会把密钥写入 `ankiauto.toml`。密钥仍用 `ankiauto-key.cmd set` 保存，或由环境变量注入；服务端会校验配置并显示未就绪原因。

### 暂停与继续

- 生成期间进度面板提供 **「暂停生成」** 和 **「继续生成」**。
- 暂停是协作式的：正在调用模型的请求会先正常收尾（无法安全地中途取消已经发出的 HTTP 请求），之后不再发起新的分块或下一阶段请求，任务状态变为「已暂停」。并发越大，收尾等待最长约等于一次请求耗时。
- 暂停期间已完成的分块和缓存都会保留；点「继续生成」后从剩余分块接着跑，不会重跑已完成分块，也不会丢失进度。页面停留在当前任务上，暂停后仍会低频刷新已完成数量。
- 暂停只对当前运行中的任务有效；服务重启后旧任务和暂停状态会失效（已完成分块仍可用缓存重跑）。

### 思政两阶段：先盘点知识，再按类型制卡

思政不再让模型“边读原文边随手出卡”，而是拆成目标不同的两次调用：

1. **知识盘点（`politics_plan.md`，不出题）**：恢复章节/小标题上下文，先找真正值得学的知识点，判断价值（`core` 核心必背 / `important` 重要理解）和记忆风险，再按知识性质路由卡型。背景铺陈、举例、过渡、整段背景罗列等进入 `skipped` 并说明原因；没有考点就返回空计划，不凑数。
2. **卡型路由规则**：
   - `point` 要点简答：核心原理、定义/关系、重要结论，或简短明确的 2–5 个并列要点；单项结论也可做成简单问答。若必须搬整段长句才能回答，说明不适合 point，应改走别的路线或跳过。
   - `quote` 原文填空：只用于容易忘、容易写错的精确措辞/限定语/固定搭配；计划必须给出原文中 2–12 字的关键词 `focus`，并解释它为什么值得精确记忆，不能整句挖空。
   - `distinguish` 易混辨析：只有原文确实给出相近概念、易混作用/方向及双方解释时才用；计划给出 `contrast` 两方名称。
   - `time` 时间线：明确的时间/会议/事件对应及考查价值；给出原文中的答案 `focus`。
3. **按计划制卡（`politics_cards.md`，不重新筛选）**：只把已批准计划写成卡，不得改卡型、新增知识点或编造原文。卡型不符、计划外卡片、缺计划元数据支持都会被确定性规则丢弃；同一计划 id 只出一张。不同卡型对应不同学习用途，不再用同一句话换空反复凑卡。
4. **章节结构和中间学习地图**：切块会识别 Markdown 标题与教材式“一、二、”标题，不把只有标题的导航行单独切成任务；长章节只按段落、真实句末或换行拆分，每个续块重复当前标题行，跨块保留完整章节路径。结果区新增 **「学习地图」** tab，逐节显示计划知识点、核心/重要分级、为什么值得学、为什么用这种卡型、易漏点、原文依据、对应卡片或未生成原因，并列出被跳过的内容。同时生成独立的 `<牌组>.学习地图.md` 可下载。
5. **最终卡片仍然纯粹**：`.apkg` / `.csv` 只含正常的正面、背面、标签、卡型；规划信息只存在于独立学习地图和中间缓存，不写入 Anki 字段，不改变 Anki 模板。学习地图是中间资料，不要导入 Anki。

### 失败恢复

- **自动失败恢复**：模型返回截断、空内容、非法 JSON 或缺字段时，自动重试一次（降低随机性）；仍失败且原块较长时，自动拆成更小的片再生成并合并结果，进度行会显示「自动重试/拆分成功」。鉴权、欠费等 HTTP 错误不会做无意义重试。
- **手动重新请求渠道**：真实思政的计划阶段有分块失败时，页面保留已成功的计划并标出失败分块；点击「重试失败分块」，服务端 `POST /api/jobs/<id>/retry` 只重新请求失败分块，已成功的计划直接命中缓存。仍有失败时禁止确认制卡。制卡阶段失败同样保留已确认的选择和已成功分块，重新请求只补失败分块。直接一键生成任务在结果区保留「重试失败分块」按钮。

安全与临时文件：

- 只监听回环地址 `127.0.0.1`，每次启动生成随机访问令牌（token）；页面与 API 都要求它，其他网页或本机程序不能直接读取文库、上传材料或创建任务。它是每次启动的临时网页口令，不是模型 API Key；自动打开的无令牌登录页只需从终端粘贴一次。
- API 密钥只存在于启动它的服务进程中，由本地密钥包装注入，不会写进页面、接口响应或浏览器存储。
- 上传文件和生成的牌组放在 `./.ankiauto/web/`，停止服务后清除；需要保留的牌组请在页面下载到本地。
- 网页界面完全由标准库 + 原生 HTML/CSS/JS 提供，无 CDN、无前端构建步骤、无需联网加载资源。

### 中间辅助文件在哪里

- **学习地图**：思政任务结果区新增 **「中间文件」** 标签页，直接在 Web 中显示 `<牌组>.学习地图.md` 的 Markdown 原文、文件名与大小，并可点「下载文件」保存。`/api/jobs/<任务 id>/files/<序号>/text` 提供经过会话鉴权的只读 JSON 预览，二进制文件与超过 512 KB 的文本不允许内嵌预览。同时保留「学习地图」结构化视图和顶部「下载学习地图」按钮。它只是规划/复习导航，不注入 `.apkg` / `.csv`。
- **CLI**：学习地图和输出牌组写在同一输出目录。例如 `ankiauto.cmd build notes.md --profile politics -o notes.apkg` 会在 `notes.apkg` 旁生成 `notes.学习地图.md`。
- **Web 人工确认阶段**：先生成 `知识计划.md`（可读计划）和 `知识计划.json`（结构化计划），页面「待确认知识计划」区域显示原文并允许逐条勾选；确认前不会调用制卡模型。确认后这两份计划文件与最终学习地图都会出现在结果区「中间文件」标签里。
- **Web 运行期间**：任务输出在 `./.ankiauto/web/<本次服务 id>/jobs/<任务 id>/output/`；上传的原件副本在同一服务目录的 `uploads/`。停止本地服务时这些临时副本会被清理，因此需要的牌组、CSV、学习地图和计划文件要在页面点击下载保存。
- **模型原始缓存**：`./.ankiauto/cache/` 会跨次启动保留以复用已付费结果，属于本地私有运行数据，不在公开仓库中，可安全清理（会失去缓存命中）。

### 从 Zotero 导入文件

网页工作台的「从 Zotero 导入文件」按钮可以连接**本机正在运行的 Zotero 桌面端**（Zotero 7+，使用其只读本地 API），不需要 Zotero API key，也不会修改 Zotero 文库：

1. 打开 Zotero 桌面客户端并保持运行。
2. 在 Zotero 中进入 **编辑 → 设置 → 高级**，确认已勾选 **「允许此计算机上的其他应用程序与 Zotero 通信」**（英文界面为 *Allow other applications on this computer to communicate with Zotero*）。未开启时 Zotero 对本地读取返回 403，页面会给出指引和「重试连接」。
3. 在 AnkiAuto 页面点击 **从 Zotero 导入文件**。连接成功后会显示可导入的文库条目；可以搜索标题 / 作者 / 年份、翻页、勾选某个条目的一个或多个附件，然后点击 **导入所选**。
4. 导入的附件会出现在材料列表里（标记「来自 Zotero」），之后与本地文件走完全相同的预览切块、生成、审阅与下载流程。

说明：

- 只读取本机个人文库中**有可导入文件附件**的顶层条目；Zotero 笔记、批注、图片、纯链接附件不会出现。支持 PDF、EPUB、HTML、Markdown / TXT、DOCX / PPTX / XLSX、RTF 等 AnkiAuto 本来就能解析的格式（DOCX / PPTX 等仍需 markitdown，扫描版 PDF 仍需 OCR）。
- 通过 `http://127.0.0.1:23119/api/` 访问官方本地 API：仅 GET 请求，无写权限；不读取 `zotero.sqlite`，也不访问 Zotero 云端账号。导入时附件字节被复制到 AnkiAuto 自己的临时上传目录，单个附件遵循 50 MB 上限，单次任务仍最多 12 个文件。
- 连接失败信息会区分「Zotero 未运行」「本地 API 被禁用」「端口不是 Zotero」等情况；单个附件读取失败（例如链接文件已被移动）只影响该附件并显示原因。
- 需要换用非默认本地 API 地址时，可在启动 AnkiAuto 前设置环境变量 `ANKIAUTO_ZOTERO_URL`（默认 `http://127.0.0.1:23119/api`）。

### 二次校验 / 调整（思政）

思政首轮生成会先经过原文硬校验；对真实模型生成的结果，还可以手动点结果区右上角的 **二次校验 / 调整**：

1. 它把**原分块 + 通过校验的卡 + 被丢弃的卡 + 丢弃原因**按块交给同一个模型再审一次（每个含候选卡的分块调用一次，额外消耗模型额度；离线演示不调用；首次完成后需主动点「重新二次校验」才会再次调用）。
2. 模型可以判定原卡正确（`ok`）、按原文给出修正版（`fixed`）、建议移除低价值/重复卡（`drop`），或标记无法修复（`unresolved`）。**任何修正版都必须再次通过全部原文硬校验，并且要与当前牌组、已剔除卡片和元数据相容**才会作为可采纳建议展示。无法解析、校验失败、会与当前卡片重复、会移除最后一张有效卡、上下文失效的建议会自动归入 `filtered` 并在页面过滤，不提供采纳按钮，也不会被「全部采纳」执行；摘要保留已自动过滤计数以便了解原因。
   审校同时检查**记忆价值**：口号、背景、零碎细节、同一考点拆成多张、挖空过大、过长清单等可被判为 `drop`「建议移除」，不必再手动从几百张卡里挑。只有确实能改成高价值卡的才给 `fixed` 建议。
3. 页面并排显示原卡与建议卡、原文依据和问题原因。你可以逐条选择「采纳调整并更新牌组」「采纳并移除该卡」或「保留原卡」，也可以点 **「全部采纳（N）」**：`POST /api/jobs/<id>/audit/accept-all` 在当前锁内重新验证并按审校顺序执行所有仍可安全采纳的建议（跳过 `filtered` 和页面已点「保留原卡」的 `exclude_ids`），一次性重新生成 `.apkg` / `.csv` 和学习地图。先写短路径暂存文件，再替换下载文件；准备失败时保留原牌组与原下载。已丢弃的卡修复后也能重新加入牌组；移除卡片后若之前被过滤的调整已经不再冲突，它会重新成为可采纳建议。
4. 建议只来自原文，不能凭空补内容；重复卡不参与二次校验。修正版会继承原卡的来源、计划知识点与变式锚点元数据；`apply` 变式卡只做价值保留/移除判断，不做文字重写。批量采纳要么整体提交，要么在构建/替换失败时不改变现有牌组与可下载文件。

## 三个 profile

| profile | 卡片类型 | 关键机制 |
|---|---|---|
| `stem` | def 定义 / cond 条件 / step 推导下一步 / trap 反例 / calc 算例 | 禁止"上述/本图"式悬空题干；一张卡一个判断 |
| `politics` | point 要点简答 / quote 原文填空 / distinguish 易混辨析 / time 时间线 | **先知识盘点与价值判断 → 按类型路由制卡 → 原文硬校验 → 可选二次校验**；章节学习地图为中间资料 |
| `lang` | 认词 / 产出 / 语境填空（同一张笔记生成 3 张卡） | 一个义项一张卡；例句必须包含该词 |

`politics` 的原文校验是它和通用工具最大的区别：提示词里写一百遍"不许改写"，都不如程序里一行子串比对。

## 命令

```
ankiauto.cmd build INPUT... --profile {stem|politics|lang}
     --deck 名字          牌组名（默认 <文件名>·<科目>）
     --format apkg|csv|both
     --output/-o 路径
     --model / --base-url / --api-key / --provider
     --chunk-size 3000    每次模型调用的字符数
     --concurrency 3      同时处理的分块数（1–8，默认 3）
     --limit N            只跑前 N 块（冒烟测试）
     --dry-run            只看切块，不调用模型
     --mock               离线假数据，验证流程用
     --no-cache / --report run.json

ankiauto.cmd profiles
ankiauto.cmd providers          # 内置提供商、默认模型、对应的 key 环境变量
ankiauto.cmd models --provider openai --base-url https://网关/v1   # 问网关有哪些模型
ankiauto.cmd prompt politics
ankiauto.cmd init --provider deepseek
ankiauto.cmd web                # 本地网页界面；--port N / --no-browser
```

退出码：`0` 成功，`1` 有分块失败或没有卡通过校验，`2` 参数/文件/配置错误。

## 密钥怎么放

工具自己不写密钥，但**别用 `setx`**，那是明文进注册表。Windows 上用自带的 DPAPI 加密存一份，只在调用时注入给子进程：

```bat
ankiauto-key.cmd set                 :: 输一次，隐藏输入，DPAPI 加密存到 %APPDATA%\ankiauto\key.clixml
ankiauto-key.cmd run build 教材.pdf --profile politics
ankiauto-key.cmd run web        # 同 ankiauto-gui.cmd，注入密钥后启动网页界面
ankiauto-key.cmd status
ankiauto-key.cmd clear
```

- 文件只能被**当前 Windows 用户 + 当前机器**解密，复制到别的机器没用。
- 密钥不进命令行、不进 shell 历史，子进程退出后环境变量即清除。
- 想换存放位置：设 `ANKIAUTO_KEY_FILE`。
- 不想存盘也可以，每次开窗口 `$env:ANKIAUTO_API_KEY = "..."`，关窗即消失。

DPAPI 防的是「静态泄露」（文件被拷走、备份被同步、误传仓库），防不了「以你的身份运行的恶意程序」——那种情况下任何本机方案都拦不住。所以配额类 key 仍建议定期更换，怀疑泄露就去后台吊销。

`--api-key` 参数能用，但会留在命令历史和进程列表里，不建议。

## 配置优先级

命令行参数 > 环境变量 > `./ankiauto.toml` > `%APPDATA%\ankiauto\config.toml` > 内置默认。

```toml
# ankiauto.toml
provider = "deepseek"
model = "deepseek-chat"
base_url = "https://api.deepseek.com/v1"
chunk_size = 2500
```

API key 环境变量：`ANKIAUTO_API_KEY`，或各家自己的（`DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` / `OPENROUTER_API_KEY` / `OPENCODE_API_KEY`）。

### OpenCode Go

有 Go 订阅时可以直接用 `opencode-go` 预设（默认 `deepseek-v4.1-flash`）：

```toml
provider = "opencode-go"
model = "deepseek-v4.1-flash"
base_url = "https://opencode.ai/inference/go/openai/v1"
```

Go 要求客户端自带 `User-Agent`，聊天请求还要有每次运行稳定的 `x-opencode-session`；AnkiAuto 已自动发送（缺了分别会被 Cloudflare 403 / 网关 400）。模型 id 是裸名（如 `deepseek-v4.1-flash`），不是 `opencode-go/<id>`；`ankiauto-key.cmd run models --provider opencode-go` 可列出当前 key 可用的模型。

> Ollama 的 base_url 必须带 `/v1`：`http://localhost:11434/v1`。少了它每个请求都是 404。

## 校验闸门

每个 profile 声明自己的校验器（`src/ankiauto/validate.py`），不通过就丢弃并在 `--report` 里记原因：

- 通用：空卡、正面=背面、依赖上下文的指代词、重复卡。
- 思政：依据句必须逐字出现在原文；quote 必须挖了 `{{c1::}}` 且背面为空，还原挖空后的完整句子必须逐字出现在依据句中；point 的每一点文字、distinguish 冒号后的解释、time 的答案都必须逐字出现在依据句中；point 正面写"（N 点）"时，背面编号数量必须等于 N；`planned_type` 要求卡片类型符合计划中的路由，拒绝计划外卡片；`politics_quality` 限制 quote 单空、8–120 字、精确短关键词，point 最多 5 点、单点/单项结论简洁，distinguish/time 保持自洽。
- 理工：背面不超过 40 字，且不能把多个判断塞进同一张卡。
- 语言：例句必须包含lemma，填空句必须有 `{{c1::}}`，释义不超过 15 字。

### 严格变式出题（apply）

- 基础卡仍以原文摘取、原文依据和确定性校验为主；理工与思政可额外生成 `apply` 变式卡，用于换问法、情境应用、反例边界、一步计算或对比，**不替代基础卡**。
- `apply` 允许改写题干与组织答案，但必须给 `operation`（`rephrase / application / counterexample / calculation / comparison`）、逐字复制到原分块的 `evidence`、原文前提 `basis`、原文答案锚点 `answer_basis`；程序要求每个前提和锚点都是 evidence 的连续原文，并且背面至少包含一个答案锚点。缺字段、编造前提、外部数字/结论或锚点未落入原文都会整卡丢弃。
- 思政 `apply` 是计划知识点的附加卡，id 必须为 `<原知识点 id>::apply`；主卡卡型、原文逐字校验不变，计划本身不能用 `apply` 取代主路线。语言词汇卡本来就不要求逐字原句，现可基于原文生成自然例句与挖空，但词汇释义、lemma、例句与填空仍有独立校验。
- 提示词与程序校验只能约束“文本可追溯、格式合规”，不能形式化证明任意推理都正确；真实内容仍可结合思政二次校验或人工抽查。原文没有把握时宁可不输出变式。

## 缓存

按 `(profile, model, prompt, 分块文本)` 的 sha256 缓存到 `./.ankiauto/cache/`。同一份材料重跑不重复计费；改了提示词或校验逻辑（`CACHE_VERSION`）会自动失效。`--mock` / 离线演示使用独立缓存命名空间，不会把真实模型结果当成假数据，也不会让演示结果污染真实缓存。

## PDF / DOCX

```bat
pip install "markitdown[pdf,docx,pptx]"
```

装了之后 DOCX/PPTX/XLSX/EPUB 等可直接解析；未安装 markitdown 时仍支持 Markdown/TXT/ORG/RST/PDF（PDF 使用随附的 pypdf）。

## 直接吃 PDF

不需要先转 Markdown，工具内部完成抽取：

```bat
ankiauto.cmd build 教材.pdf --profile politics
ankiauto.cmd qbank 题库.pdf -o 题库.apkg
```

`qbank` 不调用模型：题目、答案、解析原样搬运，只把 (1)(2) 拆成行。教材走 `build`，需要模型。

PDF 抽取处理三件 pypdf 做不好的事：去掉每页重复的页眉页码、把断行接回句子、把 PDF 里混进来的康熙部首（⼈⾊⽂）还原成正常汉字；目录页自动跳过。`vendor/` 里带了 pypdf（BSD-3），所以 Windows 上仍然零安装。

如果某份 PDF 抽出来是乱码或空文本（扫描件），说明它没有文字层，需要 OCR，这套流程处理不了。

## 目录

```
src/ankiauto/         cli / service（共享管线）/ web（本地服务）/ webui（前端资源）/ zotero（只读导入）/ review（二次校验）/ politics_pipeline（两阶段知识盘点与制卡）
                      config / parse / extract / llm / qbank / validate / cache / export / apkg
ankiauto-gui.cmd      一键启动本地网页工作台
prompts/              各科目提示词；思政分为知识盘点、按计划制卡两阶段
vendor/pypdf/         随仓库携带的 PDF 解析库（BSD-3），保证零安装
tools/extract_pdf.py  单独导出 PDF 文本（已内置，保留供排查）
tools/import_qbank.py 旧入口，等价于 `ankiauto qbank`
tools/inspect_apkg.py 不装 Anki 也能查看 .apkg 里的牌组、牌型、卡片
tests/                离线测试（pytest，含 HTTP API、界面令牌、上传/任务/下载、缓存隔离、Zotero 模拟服务、二次校验、两阶段知识计划、学习地图/纯导出、质量闸门、失败恢复、并发顺序、暂停/继续、配置优先级与安全回归）
samples/              三份可直接跑的样例材料
LICENSE               本项目 MIT 许可
THIRD_PARTY_NOTICES.md  第三方 pypdf BSD-3 许可说明
```

开发：`python -m pytest -q`（需要 pytest）与 `python tools/check_public.py`（公开树隐私/残留扫描）。

## 已知边界

- 网页版可审阅生成的卡片、查看被丢弃原因并下载；最终准确性与排版仍建议导入 Anki 后过一遍。CLI 的 `--report` 也能记录被丢了什么、为什么丢。
- 思政两阶段每个分块调用模型两次（知识盘点 + 按计划制卡），比旧流程耗时和额度更高；模型对“是否值得考”的判断仍是提醒和中间层，学习地图用于人工复核。缓存命中后不会重复调用。
- Zotero 导入只面向本机桌面端本地 API，不覆盖 Zotero 云端 Web API、群组库或仅保存在 Zotero 笔记里的纯文本；需要 Zotero 正在运行。
- 图片/表格/扫描件暂不处理（L2 才做视觉链路）。
- `.apkg` 由本仓库自己写，不需要 `genanki`；如遇 Anki 导入异常，先用 `tools/inspect_apkg.py` 看结构。

## 参与、安全与许可

- 贡献代码或提示词前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)：离线测试不访问真实模型，禁止提交密钥、个人配置、真实教材/题库及其生成产物。
- 安全问题请按 [SECURITY.md](SECURITY.md) 私密报告，不要在公开 Issue 中粘贴密钥或私人材料。
- `.github/workflows/tests.yml` 在 Ubuntu 与 Windows 的 Python 3.11 / 3.12 / 3.13 上运行同一套离线测试与公开树隐私扫描，CI 不需要 API 密钥。
- 本项目采用 [MIT License](LICENSE)；随附的 pypdf 采用 BSD-3-Clause，许可证与说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 `vendor/pypdf/LICENSE`。
