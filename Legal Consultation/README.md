# 法律咨询三段论分析 · Windows 本机 MVP

![离线自检](https://img.shields.io/badge/%E7%A6%BB%E7%BA%BF%E8%87%AA%E6%A3%80-101%20%E9%A1%B9%E9%80%9A%E8%BF%87-brightgreen)
![法条库](https://img.shields.io/badge/%E6%B3%95%E6%9D%A1%E5%BA%93-1271%20%E6%9D%A1-blue)
![相关性门槛](https://img.shields.io/badge/%E7%9B%B8%E5%85%B3%E6%80%A7%E9%97%A8%E6%A7%9B-%E6%B0%91%E4%BA%8B%2027.0%20%2F%20%E5%88%91%E4%BA%8B%2026.5-orange)
![无 torch](https://img.shields.io/badge/%E6%97%A0%20torch-%E7%BA%AF%20Python%20%2B%20Ollama%20HTTP-informational)

在你这台 Windows 机器上，不装 Linux、不装 Docker、不碰 CUDA，跑通
**大前提（法条）— 小前提（事实）— 结论** 的完整链路。

配套文档（在 `B:\demo\` 下）：
- 《法律咨询MVP-Windows本机部署方案.md》— 本骨架的实现依据
- 《法律咨询三段论推理与争议矛盾分析模型-设计方案.md》— 架构与 Schema
- 《法律咨询Demo-20天冲刺计划.md》— 范围裁剪与验收清单

---

## 0. 三个关键设计（决定了弱算力下还能用）

| 反转 | 做法 | 收益 |
|---|---|---|
| **模型只输出「判断」，不输出「文章」** | 模型只填 `met: yes/no/unclear` 这类字段，Markdown 报告由 `mvp/render.py` 模板渲染 | 输出量从 2500+ token 降到 400~700 token，小模型也能在秒级交互 |
| **模型不写法条，只选编号** | 模型只能从检索结果里选 `cited_ids`，法条原文由代码从库里取 | 即使模型很弱，「大前提」也**物理上不可能是编造的** |
| **库没覆盖就拒答** | 检索最高分低于 `MIN_RELEVANCE_SCORE` 时**不调模型**，直接拒绝 | 杜绝"拿无关条文硬编一份像模像样的错误法律意见" |

`mvp/verify.py` 是第二条红线的执行者：引用了未检索到的法条、出现"保证胜诉"这类
绝对化表述、无法条依据却给结论 —— 任一条触发就降级，不硬编结论。

### 为什么必须有第三条（真实踩坑）

实测：问「我扶起来了一个老人，但他要说是我撞的，我被讹了怎么办」——
法条库里**根本没有侵权责任/人身损害相关条文**，但 BM25 照样返回了 8 条
分数很低的无关条文（借款合同、劳动合同法、不当得利），3B 模型则"听话地"
把它们编织成了一份**完整、格式正确、看起来很专业**的错误意见，
最后校验闸门还显示 ✅ 通过。

**这是本系统最危险的失败模式**：不是"不回答"，而是"自信地答错"。
法律场景下后者危害大得多。所以加了相关性门槛。

阈值是**实测出来的**，不是拍的。但**分数会随法条库规模一起膨胀**，
所以每次扩库/改同义词都必须重标 —— 标定脚本 `B:\demo\downloads\calibrate.py`
（只跑检索、不调模型，秒回）。

**历次标定**（完整记录见 `mvp/config.py` 的 `MIN_RELEVANCE_SCORE` 注释）：

| 库规模 | 在库最低 | 库外最高 | 取门槛 |
|---|---|---|---|
| 28 条样例库 | 21.2 | 3.7 | 8.0 |
| 115 条 | ~59 | ~10 | 8.0（未重测，沿用） |
| 1271 条初标 | 51.8 | 26.1 | 40.0 ⚠️ **方法错的**，见下 |
| 1271 条重标（15 条案例） | 27.5 | 26.1 | 27.0 |
| **1271 条（50 条案例，当前）** | **27.78** | **26.1** / 53.3（公证） | **27.0** |

> ⚠️ 最后两行的差别很重要：**15 条标定集给出的"在库最低 27.5"是幸存者偏差**。
> 换成 50 条后发现有 9 条真实案例只有 12.3~21.3 分，**一直在被误拒**。
> 补规则后 50/50 全过，地板升到 27.78。**标定集要够宽，不只是够真。**
> 库外那个 53.3（房产赠与公证）是**切不掉的真重叠**，见 §6 待办。

> ⚠️ **初标 40.0 是错的，教训要留着**：那次探针是手挑的 18 条短关键词句，
> 换成 30 条真实案例后 10/15 条被误拒。**BM25 的绝对分数强烈依赖提问形态** ——
> 短关键词句分高、长散文案情分低，拿一种形态标定去判另一种形态，方法本身就错。
> 现在的门槛由 `tools/benchmark.py` 的**真实案例**标定，民事门槛见
> `mvp/config.py:MIN_RELEVANCE_SCORE`，刑事见 `mvp/modes.py:CRIMINAL_TUNING`。

> 取舍原则：**在库问题被误拒（说"不知道"）远比库外问题被硬答（给出错误法律意见）安全。**
> 库扩容后若出现误拒，用 `LEGAL_MIN_RELEVANCE_SCORE` 往下调。

---

## 0.5 三个模式：民事 / 刑事 / 程序

同一套 CLI 现在有三种分析模式，**按问题自动判定**，不用加开关。

| | 民事 | 刑事 | 程序 |
|---|---|---|---|
| 回答什么 | 权利能不能主张 | **构成什么罪** | **程序上怎么办** |
| 框架 | 大前提 → 要件涵摄 → 结论 | **四要件**（主体/客体/主观/客观） | **法定条件** + 阶段/管辖/期限 |
| 法条库 | `articles.jsonl`（**1271 条**） | `criminal.jsonl`（**506 条**） | `procedure_criminal.jsonl`（**308 条**） |
| 提示词 | `prompts/sys.md` | `sys_criminal.md` | `sys_procedure.md` |
| Schema | `schema/analysis.json` | `analysis_criminal.json` | `analysis_procedure.json` |
| 检索调参 | `CIVIL_TUNING` | `CRIMINAL_TUNING` | `PROCEDURE_TUNING` |
| 相关性门槛 | **27.0** | **26.5** | **10.0** |
| 报告结构 | 六节 | 八节 | 七节 |

> **为什么程序要单独一档，而不是并进刑事库**：刑事那套是四要件，回答"构成什么罪"；
> 而「我哥被刑拘了能取保候审吗」问的是**程序** —— 套四要件会得出
> 「犯罪主体：✅满足」这种对用户毫无用处的废话。
> 两者的提示词、Schema、报告结构、该拒答的边界都不同。

```bat
scripts\run.bat "我哥被刑拘了能取保候审吗"
🧭 识别为：程序　（程序信号 取保候审、取保、刑拘）
```

⚠️ **程序档的库用 `xss_` 前缀，`short` 写「刑事诉讼法」而不是「刑法」** ——
`verify.is_charge_name()` 靠 `short == "刑法"` 判断罪名，写成「刑法」会让
程序法条文被误判成罪名条文，`derive_charge()` 随即从"取保候审的条件"里
推导出罪名来。`tests/test_procedure.py` 有专门断言钉住这一条。

> **检索调参已按模式拆开**（`mvp/modes.py` 的 `RetrievalTuning`）。此前两套
> 语料的同义词/加权/门槛都挤在全局 `config.py` 里，刑事只能靠"民事值 + 局部覆盖"，
> 容易漏改。现在每个模式持有一份完整的 `RetrievalTuning`：民事的 `CIVIL_TUNING`
> 全部沿用 `config.py` 现有值（改动为零），刑事的 `CRIMINAL_TUNING` 自成一档。
> **改刑事检索时只动 `CRIMINAL_TUNING`，不会再误伤民事。**

```bat
scripts\run.bat "甲开车在地下车库撞死一个睡觉的保洁阿姨，如何定性"
🧭 识别为：刑事　（刑事信号 定性、撞死）
```

### 判定是两层的，缺一不可

1. **关键词加权**（`mvp/mode_detect.py`，纯规则、不调模型）：
   刑事信号 3 分、"XX罪"类词 1 分、民事信号 2 分，比大小。
2. **检索第二意见**（`refine_by_retrieval`）：关键词是字面匹配，会失手 ——
   - 「别人先动手我反击」不含"正当防卫" → 关键词判成民事；
   - 「商标被抢注」含"被抢" → 关键词判成刑事。
   用两边的**检索闸门**当第二意见：判定的那边检索不出来、另一边出得来，就改判。
   两边都查不到时**一律回落民事** —— 刑事是更重的判断，双方都没把握时不该送给用户。

实测 18/18 判定正确。判定结果**每次都会打印**，可用 `--mode civil|criminal` 覆盖。

> ⚠️ 混合问题（如「夫妻共同财产包括诈骗所得吗」）必然有误判。
> 自动判定可以是默认，但不能是黑箱 —— 所以坚持打印判定依据。

---

## 0.6 诉讼时效由**代码**算，不由模型算　★ 价值证明点

这是本系统对通用大模型最直观的一个胜出点，也是最早被记录下来的短板：

> 实测模型把「去年3月借款」判成**"已超过三年诉讼时效"** —— 实际才一年多。
> 日期间隔是**算术问题**，不该交给语言模型。

所以这一层与 `rules.py` 同源（纯规则 + 日历算术，零显存，与模型完全独立），
报告里单独成段。两者不一致时**以代码为准**：

```
**诉讼时效计算**（由代码计算，非模型生成）

| 项目 | 结果 |
|---|---|
| 基础日期 | 2025-03-01（原文「去年3月」） |
| 约定履行期 | 3个月 |
| 起算日 | 2025-06-01 |
| 时效期间 | 3 年（《民法典》188 条） |
| 届满日 | 2028-06-01 |
| 距今 | 尚有 **615 天** |
| 是否已过 | **未过诉讼时效** ✅ |

依据：《民法典》188 条、《民法典》195 条
- 中断事由（195 条）：权利人提出履行请求（命中：催）
```

**法条依据**（原文由法条库提供，代码里不重写）：民法典 **188**（三年 / 起算点 /
20 年上限）、**189**（分期履行自最后一期起算）、**192**（届满后义务人可抗辩）、
**194**（中止）、**195**（中断）、**196**（不适用时效的请求权）、**200/201**（按公历计算）。

**几个刻意的设计取舍**：

- **只在用户真的在问"过没过期"时才出现**（命中 `TIME_WORDS` 且能解析出日期）。
  每份报告都挂一段"未能计算"只会稀释真正重要的信息。
- **中止/中断一律不假装算得准**：中断后期间要**重新计算**，而"催款那天"通常
  只有口语描述、拿不到确切日期 —— 所以算出的届满日被标注为**保守下限**，
  而不是最终答案。
- **月级精度会明说**："去年3月"具体哪天无从得知，按当月 1 日算，
  并把这一条写进报告。
- **只对民事生效**。刑事那边是「追诉时效」（《刑法》87~89 条），
  起算点、期间、中断规则全不同 —— **尚未实现，宁可不给，也不给错**。

回归保护在 `tests/test_offline.py::test_limitation`（40 项），
覆盖起算点三种写法、中断三事由、中止、分期、20 年上限、196 排除、
日历月末夹取与闰年。⭐ 其中第 ① 组就是"模型算错、代码算对"那条的断言 ——
**哪天有人"优化"日期逻辑把它算错，那里会立刻红**。

---

## 1. 目录结构

```
Legal Consultation\
├─ .venv\                     # 虚拟环境（setup.ps1 生成）
├─ data\norms\articles.jsonl  # 民事法条库（JSONL，每行一条）
│           criminal.jsonl    # 刑事法条库
│           procedure_criminal.jsonl  # 程序法条库（刑诉法）
├─ prompts\sys.md             # 民事提示词（精简过：只让模型填判断，不写文章）
│          sys_criminal.md    # 刑事（四要件）
│          sys_procedure.md   # 程序（法定条件 + 阶段/期限）
├─ schema\analysis.json       # Ollama structured output 的 JSON Schema
│         analysis_criminal.json / analysis_procedure.json
├─ artifacts\                 # 索引缓存（bm25.pkl，自动生成）
├─ logs\audit.jsonl           # 审计日志（append-only，自动生成）
├─ out\                       # 生成的报告（*.md，自动生成）
├─ mvp\
│  ├─ config.py               # 路径 / 模型参数 / 合规常量
│  ├─ norms.py                # 法条库加载 + BM25 + 条号精确命中
│  ├─ rules.py                # 规则矛盾引擎（零显存，替代微调小模型 M2）
│  ├─ limitation.py           # 诉讼时效计算器（★ 由代码算，不由模型算）
│  ├─ embed.py                # 向量补充检索（bge-m3，BM25 之外的第二路）
│  ├─ modes.py                # 民事/刑事两个模式的检索调参与提示词
│  ├─ mode_detect.py          # 按问题自动判定民事/刑事（纯规则）
│  ├─ llm.py                  # Ollama 客户端（httpx，无 torch）
│  ├─ verify.py               # 校验闸门
│  ├─ render.py               # Markdown 模板渲染
│  ├─ analyse.py              # 主流程编排
│  └─ cli.py                  # 命令行入口
├─ tools\                     # 探针 / 基准 / 一致性 / 审计统计（都不调模型或只读日志）
├─ tests\test_offline.py      # 离线自检（不依赖 Ollama）
└─ scripts\setup.ps1 / run.ps1 / run.bat
```

---

## 2. 安装与运行

### 2.1 一条命令初始化

```powershell
cd "B:\demo\Legal Consultation"
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

脚本会：选解释器（优先 `py -3.12`，且**实机验证**每个候选）→ 建 `.venv`
→ 装 `httpx` + `jieba`（pip 失败自动回退到无 pip 方案）→ 跑离线自检。
装完后**不依赖 Ollama 也能验证**检索、规则引擎、校验闸门、报告渲染四段。

> 本机没有 `pwsh`（只有 Windows PowerShell 5.1），所以上面的命令用
> `powershell`。`pwsh -File ...` 会报"无法将 pwsh 识别为 cmdlet"。

### 2.2 装 Ollama（已装好，此处为复现步骤）

**当前实机状态（已验证）：** Ollama 0.34.2 装在 `B:\Ollama\`，
模型在 `B:\ollama-models\`（主力 `qwen2.5:7b-instruct`，另有 1.5b 仅用于验链路），
**Vulkan 跑在 780M 上**，实测生成 **~53 tok/s**。

> 端到端耗时随模型变：3b 约 21~25 秒，**7b 约 46 秒**。
> 7b 慢一倍但错的方向不同 —— 见 §6「模型层」。

```powershell
# 安装（本机用的是手动下载的 OllamaSetup.exe，Inno Setup 支持 /DIR）
OllamaSetup.exe /DIR="B:\Ollama" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART

# 环境变量（缺一不可，见下面两条 ⭐ 说明）
[Environment]::SetEnvironmentVariable('OLLAMA_MODELS','B:\ollama-models','User')
[Environment]::SetEnvironmentVariable('OLLAMA_IGPU_ENABLE','1','User')   # ⭐ 必须
[Environment]::SetEnvironmentVariable('OLLAMA_NUM_PARALLEL','1','User')
[Environment]::SetEnvironmentVariable('OLLAMA_MAX_LOADED_MODELS','1','User')
[Environment]::SetEnvironmentVariable('OLLAMA_KV_CACHE_TYPE','q8_0','User')
[Environment]::SetEnvironmentVariable('OLLAMA_FLASH_ATTENTION','1','User')

ollama pull qwen2.5:1.5b-instruct   # 仅用于验链路（约 1GB）
ollama pull qwen2.5:7b-instruct     # 主力模型（约 4.7GB）
```

#### ⭐ 坑 1：核显必须显式开启 `OLLAMA_IGPU_ENABLE=1`

新版 Ollama **默认丢弃核显**。不设这个变量，即使 Vulkan 正常、780M 被正确
识别，也会被跳过退回 CPU：

```
level=INFO msg="dropping integrated GPU; to enable, set OLLAMA_IGPU_ENABLE=1"
  library=Vulkan name=Vulkan0 description="AMD Radeon 780M Graphics"
```

> 注意：《法律咨询MVP-Windows本机部署方案》§0 说"Vulkan 默认就开，不用你配"——
> 那对**独显**成立，对**核显**在 0.34.2 上已不成立。加上变量后日志变为
> `inference compute library=Vulkan type=iGPU total="17.9 GiB"`，
> `ollama ps` 显示 `100% GPU`。

本机的 MuMu / Parsec 虚拟显示适配器**没有**干扰 Vulkan 枚举，
`GGML_VK_VISIBLE_DEVICES` 用不上（保留备查）。

#### ⭐ 坑 2：托盘程序的模型目录与 `ollama serve` 不一致

实测：`OLLAMA_MODELS` 对 **`ollama serve`（命令行）生效**，
但**托盘程序 `ollama app.exe` 忽略它**，会回落到默认的
`C:\Users\qqq35\.ollama\models`：

```
level=WARN msg="models path not accessible, using default"
  path=C:\Users\qqq35\.ollama\models
```

0.34 版托盘程序带了独立的设置存储（`%LOCALAPPDATA%\Ollama\db.sqlite`），
不再单纯读环境变量。**后果：开机自启的托盘程序会去 C 盘找模型，
看不到放在 B 盘的模型。**

当前采用的做法：用 `ollama serve` 启动（它认 `OLLAMA_MODELS`），
并让 `OLLAMA_IGPU_ENABLE` 等变量在进程环境里生效。为此加了脚本：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-ollama.ps1
# 幂等：已在跑就只报告状态；启动后会打印 ollama ps，方便确认是不是 100% GPU
```

若你希望继续用托盘自启，需要把模型放回 C 盘默认目录，
或在托盘程序的设置界面里改模型路径。

**⭐ 本机特有：系统代理会拦掉 Ollama 连接（已修）**

本机开着 Windows 系统代理（`ProxyServer = 127.0.0.1:10090`，mitmproxy）。
`ProxyOverride` 里虽然写了 `127.*`，但 **httpx 只读 `ProxyServer`、
不读绕过列表**，结果连 `127.0.0.1:11434` 也会被塞进代理，
报的是极具误导性的 `502 Bad Gateway`（看起来像 Ollama 挂了，其实没有）。

`mvp/llm.py::_client()` 因此显式使用 `trust_env=False`：Ollama 永远在本机，
不需要也不该走任何代理。修复前报 502，修复后正确地报
`WinError 10061 目标计算机积极拒绝` —— 这才是"Ollama 没启动"的真实信号。

> 如果你在别处也遇到 Python 连本机端口异常，检查 `urllib.request.getproxies()`。

### 2.3 跑一次咨询

**⭐ 先确认你在哪个 shell 里。** 这一步踩过坑，务必看清：

| 你的提示符长什么样 | 你在哪 | 该用哪条命令 |
|---|---|---|
| `B:\demo\Legal Consultation>` | **cmd.exe** | `scripts\run.bat "问题"` |
| `PS B:\demo\Legal Consultation>` | PowerShell | `.\scripts\run.ps1 "问题"` |

**在 cmd 里敲 `.\scripts\run.ps1` 不会运行它** —— Windows 会按文件关联
**用记事本打开这个文件**（你会看到一个 run.ps1 的记事本窗口）。这是 cmd
不认识 `.ps1` 的表现，不是脚本坏了。

**cmd.exe 用法**（推荐，`run.bat` 是专为 cmd / 双击写的）：

```bat
scripts\run.bat "去年3月我借给朋友10万，说好3个月还，到现在没还，只有转账记录和催款微信。我能要回钱吗？"
scripts\run.bat                       :: 交互模式，输 q 退出
scripts\run.bat -f tests\sample_query.txt
```

也可以继续用 PowerShell 脚本，只是要在 cmd 里显式调用 powershell：

```bat
powershell -ExecutionPolicy Bypass -File scripts\run.ps1 "问题..."
```

**PowerShell 用法**：

```powershell
.\scripts\run.ps1 "去年3月我借给朋友10万，说好3个月还，到现在没还，只有转账记录和催款微信。我能要回钱吗？"

.\scripts\run.ps1 -File .\tests\sample_query.txt   # 从文件读
.\scripts\run.ps1 -Check                            # 环境自检
.\scripts\run.ps1 -Search "催告 返还"                # 只跑检索，不调模型
.\scripts\run.ps1                                   # 交互模式
```

> **开关两种写法都认**：`-Search` 和 `--search` 等价（`-File/-Check/-Model` 同理）。
> 这样 cmd 的 `run.bat` 和 PowerShell 的 `run.ps1` 命令完全一致，
> 不会出现"照着文档敲却报参数错误"。

#### ⭐ `-Search`：扩库时的主力工具

**不调模型、秒回、免费**，并会打印**原始分数**和门槛判定。
想知道某个领域现在能不能答，先用它探一下：

```bat
scripts\run.bat -Search "我扶起来了一个老人，他讹我"
```

```
查询：我扶起来了一个老人，他讹我
门槛：8　最高分：3.5

⚠️  全部低于门槛 —— 本系统会拒绝作答（这是设计如此，不是故障）。
   当前收录领域：劳动合同法、民事诉讼法、民法典、民间借贷规定（共 28 条）
   需扩展：往 data/norms/articles.jsonl 加条文
```

加完条文再跑一次，看到 `✅ 过门槛` 就成了 —— 全程不用等模型。

也可以直接用 python：

```powershell
.\.venv\Scripts\Activate.ps1
python -m mvp.cli "……"
python -m tests.test_offline
```

---

## 3. 换模型 / 调参

优先级：命令行 `--model` > 环境变量 > 默认值。

```powershell
.\scripts\run.ps1 --model qwen2.5:1.5b-instruct "……"   # 1.5B，更快但更笨
$env:LEGAL_NUM_CTX=4096                                 # 内存吃紧时降到 4096
$env:LEGAL_TOP_K=6                                      # 少喂几条法条，省 context
```

完整可调项见 `.env.example`，路径可调项见 `mvp/config.py` 顶部。

### 3.1 检索召回的三个加权项（调参重点）

纯 BM25 在法律语料上有两个系统性缺陷，`mvp/norms.py::Retriever.search`
用三层加权补齐，参数都在 `mvp/config.py`：

| 机制 | 解决什么 | 参数 | 默认 |
|---|---|---|---|
| `SYNONYMS` 同义词扩展 | 用户说"没打借条""催款微信"，库里写的是"债权凭证""催告" | 字典，直接加条目 | 8 组 |
| `TIME_BOOST` 时效信号 | 问"过了多久/还能不能告"时，把诉讼时效条文顶进 Top-K，否则被借款合同高频词挤掉 | `LEGAL_TIME_BOOST` | 20 |
| `PRIORITY_BOOST` 核心条文 | BM25 的长度归一化系统性压低短条文（679 条只有一句话），但它是本领域最常用的请求权基础 | `LEGAL_PRIORITY_BOOST` | 20（举证责任组按 `EVIDENCE_BOOST_RATIO` 减半） |

> 调这三个值后**必须**跑 `python -m tests.test_offline`：检索断言会直接
> 告诉你核心条文有没有掉出 Top-K。数值不是拍的，样例库下 679 裸 BM25
> 约 5 分、Top-8 门槛约 21 分，所以取 20。

---

## 4. 关于 Python 版本

阶段一依赖只有 `httpx` + `jieba`，**均为纯 Python**，3.11~3.14 都能跑。
文档推荐 3.12，是因为后面如果要走 torch 路线 3.14 还没有 wheel。

**当前状态：本机两个版本都在，`.venv` 已建在 3.12 上。**

| 版本 | 路径 | 说明 |
|---|---|---|
| **3.12.10** | `A:\Python\Python312\` | 文档推荐版本，**`.venv` 用的就是它** |
| 3.14.3 | `A:\python\python314\` | 原 `python311` 目录已改名（见下） |

```powershell
py -3.12 --version   # -> Python 3.12.10
py -3.14 --version   # -> Python 3.14.3
```

> 为什么 3.12 而不是最新的 3.12.14：**3.12.11 起只剩源码包，不再提供
> Windows 安装器**（安全维护版）。3.12.10 是最后一个带 `amd64.exe` 的版本，
> 这也正是 Python 官方下载页「Windows installer」的最后一个 3.12。

已修复的历史问题（都曾让脚本静默卡死 / 误报失败）：

- **目录名误导**：`A:\python\python311` 实际装的是 3.14.3。现已改名为
  `python314`。改名后 `py` 启动器的 3.14 注册项和系统 PATH 都指向了旧路径，
  前者已修（`py -3.14` 恢复正常），**后者仍是坏的**，见 §4.2。
- **`py -0p` 注册失效**：注册表里 3.14 的 `InstallPath` 指向不存在的
  `A:\python\`，`py -3.14` 报 "Unable to create process"。已修正为
  `A:\python\python314\`（改前备份在 `B:\demo\downloads\py314-registry-backup.reg`）。
- **`setup.ps1` 无限挂起**：`Invoke-Quiet` 的参数原本叫 `$Args`，而 `$Args`
  是 PowerShell 自动变量，同名导致参数绑定拿不到值（实测 Count=0），
  `& $Exe @Arguments` 退化成裸调用 —— 对 `py` 就是打开交互式 REPL 永久挂住。
  已改名为 `$Arguments`。
- **GBK 编码崩溃**：输出被重定向/管道时 Python 用 GBK 写 stdout，打印 ✅ 直接
  `UnicodeEncodeError`，导致自检明明跑通却报"未通过"。已在 `mvp/__init__.py`
  统一把 stdout/stderr 切到 UTF-8。

- `setup.ps1` 的 `Resolve-BasePython` 不信任 `py` 的输出，
  每个候选都会**实机跑一次**验证能用才采纳（这个设计救过场，保留）。
- 重建 venv：`powershell -File scripts\setup.ps1 -Force`
- **本项目刻意不引入 torch**，全部推理走 Ollama 的 HTTP API。

### 4.2 ⚠️ 遗留：系统 PATH 里的 python 指向已失效

`A:\python\python311` 改名后，**系统级（Machine）PATH** 里那条
`A:\python\python311` 就成了死路径，导致裸敲 `python` 会落到
Microsoft Store 的占位程序（无输出）。修它需要管理员权限。

目前不影响本项目：`run.ps1` / `setup.ps1` 都用 `.venv\Scripts\python.exe`
绝对路径，`py -3.12` / `py -3.14` 也都正常。

如果想让裸 `python` 也能用，在**用户级** PATH 加一条即可（免管理员）：

```powershell
# 把 A:\python\python314 加到用户 PATH，让 python 重新指向 3.14.3
$p = [Environment]::GetEnvironmentVariable('Path','User')
if ($p -notlike '*A:\python\python314*') {
    [Environment]::SetEnvironmentVariable('Path', "$p;A:\python\python314", 'User')
}
```

### 4.1 依赖安装（含受限环境兜底）

**当前状态：pip 正常可用。** `httpx` 与 `jieba` 均已通过标准 pip 装进 `.venv`：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

> 历史踩坑：早先在本工作区里 pip 曾**无法完成安装**，报错为环境限制新建子目录写入
> （`PermissionError: [Errno 13] ... pip-unpack-xxxx\httpx-...whl.metadata`），
> `ensurepip` / `pip install` / `pip download` 全部失败，与包本身无关。
> 该限制当前已不再出现（jieba 0.42.1 由源码包现场构建 wheel 安装成功）。
> 下面的兜底路径**保留**，供限制再次出现时使用。

`setup.ps1` 会自动依次尝试两条兜底路径：

1. 把 `TEMP`/`TMP` 指向工作区内已存在的 `artifacts\tmp` 再跑 pip；
2. 仍失败则调用 `scripts/bootstrap_deps.py` —— 自己查 PyPI JSON API、
   解析依赖、下载 wheel 并用 `zipfile`/`tarfile` 直接解压进 site-packages，
   **全程不依赖 pip 的临时目录**。

```powershell
# 单独跑兜底安装器
.\.venv\Scripts\python.exe scripts\bootstrap_deps.py httpx jieba
```

> 说明：`scripts/bootstrap_deps.ps1` 是同一思路的 PowerShell 版本，
> 但在本机上新版 PowerShell（`pwsh`）不存在、且 PS 5.1 的 TLS 访问 PyPI
> 会失败（"基础连接已经关闭"），所以实际可用的是 **Python 版**。
> `.ps1` 脚本一律保存为 **UTF-8 with BOM**，否则 PS 5.1 按 ANSI 读取，
> 中文注释会把脚本解析搞崩。

`jieba` 的词典缓存也被显式重定向到 `artifacts\jieba\`，不再写系统临时目录
（见 `mvp/norms.py::init_jieba_cache`），否则受限环境下首次
加载会直接崩。

---

## 5. 法条库维护（第一优先级）

### 5.1 当前库状态

> 现在有**两个库**：民事 `articles.jsonl`（**1271 条**）与刑事 `criminal.jsonl`（**506 条**）。
> 本节主要讲民事；刑事库的来源与做法见 §5.5。
>
> 核实方式：`grep -c '^{' data/norms/articles.jsonl`

**民事 1271 条**，覆盖 5 个领域：

| 法规 | 条数 | 领域 |
|---|---|---|
| 民法典 | 1260 | 全量（7 编 1260 条，编号连续无缺号） |
| 劳动合同法 | 7 | 劳动争议 |
| 民间借贷规定 | 3 | 借贷举证 |
| 民事诉讼法 | 1 | 举证责任 |

**民法典全量入库（2026-09-23）来自权威原文**，不是凭记忆录入的：

- 数据源：新华社受权发布的《中华人民共和国民法典》全文
  （经贵州省人大网转载：`gzrd.gov.cn/xwzx/rdyw/202006/t20200602_77652025.html`）
- 解析出 **1260 条、编号 1~1260 连续无缺号**，确认全文完整
- 转换脚本与中间产物保留在 `B:\demo\downloads\`：
  `parse_mfd.py`（HTML→JSON）、`resolve_targets.py`（按原文反查条号）、
  `expand_norms.py`（写入 JSONL）、`mfd_articles.json`（全文）
- 历次备份：`downloads\articles.jsonl.bak-28`（28 条）、
  `data\norms\articles.jsonl.bak-115`（115 条）

> ⚠️ 原有的 28 条仍是"按记忆录入、未经校对"，正式使用前仍需核对。
> 民法典的 1260 条虽是权威原文，但**仍然建议抽查一遍**（见 §6 待办）。
> ⚠️ 那 11 条劳动合同法/民间借贷规定/民事诉讼法**仍缺 `source` 与 `effective_from`**
> —— 见 `data/norms/articles.jsonl` 头部注释，正式使用前需对照 flk.npc.gov.cn 补全。

### 5.2 ⭐ 条号必须由原文反查，不能凭记忆

第一次扩库时手写映射「第 1243 条 = 饲养动物」，实际 1243 是
"未经许可进入高度危险活动区域"，**整段错位**（饲养动物其实是 1245）。
这类错误靠记忆必然发生。

所以 `resolve_targets.py` 改成：给一段**可辨识的条文原文片段**，
脚本在全文里反查它属于哪一条。**映射由文本推出，不由记忆推出。**

### 5.3 加条文的方法

每行一条 JSON，追加到 `data\norms\articles.jsonl` 末尾：

```json
{"id":"civil_184","law":"中华人民共和国民法典","short":"民法典",
 "no":"第一百八十四条","num":184,"text":"因自愿实施紧急救助行为造成受助人损害的，救助人不承担民事责任。",
 "hierarchy":"法律","status":"effective","tags":["好人条款","扶老人","紧急救助"],
 "effective_from":"2021-01-01","source":"新华社受权发布全文"}
```

- `id` 全局唯一，统一用 `简称_阿拉伯条号`（民法典一律 `civil_<num>`）。
- `short` 用于提示词显示和条号反查，必须与《简称》一致。
- **`tags` 要混入口语说法**（如"扶老人""狗咬人""押金"）。
  BM25 靠字面匹配，用户不会说"紧急救助行为"这种法言法语。
  这是召回成败的关键，可参考 `mvp/config.py::SYNONYMS` 里已有的词组。
- 空行与 `#` 开头的行会被忽略，合规提示可直接写在文件头部。

> **什么时候生效？** 新建 `Retriever` 时读一次文件，之后不再看文件。
> - **交互模式（`咨询>`）里改库**：会在你下一次提问前自动重载，并打印
>   `🔄 检测到法条库变更，已重新加载：115 → 118 条`。边聊边加条文不用退出。
> - **单次运行**（`run.bat "问题"`）：每次启动都是新的，天然读到最新。
>
> 早期版本没有这个检查，在另一个窗口加完条文、回来提问却毫无变化，
> 只会以为"加了没用" —— 这个坑已修。

### 5.4 ⚠️ 改完库必须做两件事

**① 跑自检**（断言会告诉你核心条文有没有掉出 Top-8）：

```powershell
.\.venv\Scripts\python.exe -m tests.test_offline
```

**② 重新标定加权值**（这一步最容易被忽略）：

BM25 的 IDF 是在当前语料上算的，**库越大、裸分数越高，固定的加权值就越不够看**。
实测：库从 28 条扩到 115 条时，裸 BM25 从 ~21 涨到 ~59，而 `PRIORITY_BOOST`
还是 20，结果《民法典》679 条（自然人间借款，核心请求权基础）**直接被挤出 Top-8**。
标定后取 **40**；民法典全量入库（1271 条）后复测仍是 40，未再动。

涉及的两个旋钮（都在 `mvp/config.py`）：

| 旋钮 | 作用 | 当前值 |
|---|---|---|
| `PRIORITY_BOOST` | 把核心请求权基础条文顶进 Top-K | 40 |
| `TIME_BOOST` | 把诉讼时效条文顶进 Top-K | 40 |

**新领域接入后，同样要检查那里的核心条文能不能排进 Top-8**，
必要时为该领域加一条 `PRIORITY_RULES`。

### 5.5 刑事法条库（506 条）

同样是**权威原文驱动**，不凭记忆：

- 来源：四川省公安厅刊载《中华人民共和国刑法（2023年修正）》
  （`gat.sc.gov.cn`，实测可用）
- 解析出 **452 个主条号、1~452 连续无缺号**，另有 **53 个「之一/之二」条**
  （刑法修正案加条留下的，如第 133 条之一 危险驾驶罪），共 **505 条**
- 另加 **1 条《道路交通安全法》第 119 条**（`traffic_119`，"道路/车辆/交通事故"
  的法定定义）—— 交通肇事罪要判"是否在道路上"，靠的就是这条
- **⭐ 原文自带 `【罪名】` 标记**（如"第一百三十三条　【交通肇事罪】…"），
  罪名直接从原文抽取，**省掉了外挂两高罪名表**这一环 ——
  也就避免了一次"条号↔罪名"人工对应出错的机会（民法典那次就栽在人工映射上）
- ⚠️ 原先「一个条文只存一个罪名」是 `UNBACKED_CHARGE` 盲区的来源：
  第 114 条只存了【放火罪】，同条正文里还有决水/爆炸/投放危险物质/
  以危险方法危害公共安全，那些认不出来。**2026-09-25 已修**（见 §6）——
  罪名本来就写在正文的【】标记里，只是原先没读全，**不需要外挂两高词表**。
- 转换脚本与全文留在 `B:\demo\downloads\`：
  `parse_criminal.py`、`expand_criminal.py`、`criminal_articles.json`、`xf.html`、
  `add_road_def.py`（补 119 条）

tags 两级策略：**罪名全自动抽取**（覆盖全部条文）+ **高频条文人工补口语词**（104 条）。
后者不能省：用户说"撞死人"，条文写的是"违反交通运输管理法规，因而发生重大事故"，
不补就必然召不回。

#### ⚠️ 触发词必须写多字词组，不能写裸字

实测踩坑：加权触发词里写了裸字 `"抢"`，结果「商标被**抢**注」这种无关提问
也命中了财产类加权，直接加 40 分**顶穿相关性门槛**，让库外问题重新被硬答。
已全部改成 `"抢劫"/"抢夺"/"抢东西"` 这类多字词组。**宁可少命中，不可误命中。**

同理，口语变体要覆盖真实语序：「他把**人打了**」不含"打人"、
「有人**骗我**钱」不含"骗钱"，只写规范说法会让这两类最常问的问题被误拒
（实测从 4.5 / 5.4 分被误拒，补后升到 42.1 / 51.1 分）。

### 5.6 程序法条库（刑诉法 308 条）

来源：甘肃省人民检察院刊载的《中华人民共和国刑事诉讼法》（2018 年修正）全文，
由 `downloads/parse_xss.py` 解析、`expand_procedure.py` 入库。

- ⚠️ **解析时发现源站一处笔误**：把「第三百零一条」写成了「第二百零一条」
  （那条夹在第 300 与第 302 条之间，属强制医疗程序），导致 201 出现两次、301 缺失。
  已按**条序倒退**判定补正，并在脚本输出里**大声报出来** —— 不是静默修。
  脚本末尾照常报缺号/重复，源站真缺条文时不会被掩盖。
- **id 前缀 `xss_`，`short` 写「刑事诉讼法」**（⚠️ 不能写「刑法」，见 §0.5）。
- **没有 `charge` 字段** —— 程序法不带罪名。
- tags = 结构（编/章名，自动）+ 口语词（**49 条**人工补）。
  这一档的词汇鸿沟尤其大：用户说"刑拘""保释""关多久"，
  法条写"拘留""取保候审""羁押期限"，不补这层连门槛都过不去。

---

## 6. 当前进度 / 下一步

已在本机跑通并验证：

**基础设施**

- [x] 项目骨架 + 11 个模块（`mvp/`）+ 离线自检（**59 项断言全绿**）
- [x] `httpx` / `jieba` 已装进 `.venv`（标准 pip 安装，Python 3.12.10）
- [x] `setup.ps1` 一行跑通：选解释器 → 建 venv → 装依赖 → 自检（exit 0）
- [x] Ollama 0.34.2 装到 `B:\Ollama\`，模型在 `B:\ollama-models\`
- [x] **Vulkan 跑通核显**：780M，实测 ~53 tok/s（见 §2.2 坑 1），`100% GPU`

**法条库**

- [x] **民法典全量入库**：民事库 **1271 条**（民法典 1260 + 劳动合同法 7 +
      民间借贷规定 3 + 民事诉讼法 1），取自权威原文而非记忆（见 §5.1）
- [x] **刑事库 506 条**：全量刑法 505 + 道路交通安全法 119 条（见 §5.5）
- [x] 刑事模式（见 §0.5）：四要件框架、独立提示词/Schema/渲染
- [x] 模式自动判定（关键词 + 检索第二意见），实测 18/18 正确
- [x] 刑事离线自检 84 项全绿（`python -m tests.test_criminal`）

**检索层**

- [x] 检索层三层加权（同义词 → 核心条文加权 → 时效加权），核心条文稳定进 Top-8
- [x] 虚词过滤：修掉 BM25 虚词 IDF 畸高导致的排序污染与闸门击穿
- [x] **向量补充检索**（`bge-m3`，`mvp/embed.py`）：BM25 打底 + 向量补充，
      **不是 RRF 全融合**（实测 RRF 会打乱 BM25 序列、导致模型挑错条文）
- [x] **相关性闸门**：库外问题拒答，不再输出自信的错误意见（见 §0）
- [x] `-Search` 诊断模式：打印原始分数 + 门槛判定，扩库时秒回验证
- [x] 门槛已按**真实案例**重标（民事 27.0 / 刑事 26.5），不再用手挑短句

**模型层**

- [x] **主力模型换 7b**（`qwen2.5:7b-instruct`，约 46s/次）：3b 的错是
      **方向性**的（c11 赠与、c12 限民答反），法律场景下比"答不出来"危险得多
- [x] **截断重试**：`llm.py` 识别 `done_reason=length` → 抛 `TruncatedError`
      → `analyse.py` 重试一次，`meta.retried` 写入审计日志
- [x] 大前提逐字一致（与 `articles.jsonl` 原文完全一致）
- [x] 规则引擎误报已修（日期 vs 期限不再互撞，含回归测试）

**未完成 / 待办**（详见 `C:\Users\qqq35\Desktop\法律咨询系统-后续任务清单.md`）

- [ ] ⚠️⚠️ **检索层是当前唯一的天花板，不是模型** ——
      基准测试的失败**几乎全是"未过门槛被拒答"**：民事 41/50、刑事 37/50。
      **能召回到的就能答对**，解法是补规则/扩库，**不是换模型**。
      ✅ **2026-09-25 已修**：补了 11 组同义词 + 19 组 `PRIORITY_RULES` 后，
      **民事 50/50、刑事 50/50**，库外分布**逐条不变**（没有制造噪声）。
      诊断方法固化为：先跑 `tools.probe` → 看被拒条目的候选条文与分数 →
      按"排第 1 但分低"（加 `PRIORITY_RULES`）与"字面不重合"（加 `SYNONYMS`）分头下药。
      ⚠️ **踩到并已修正的坑**：新触发词 `"修车"` 命中了 n14「赔**修车**费用」
      （争点在借用物损害，不在承揽），把承揽条文顶到 46 分、挤出正解 ——
      和当年删掉「车祸」那条是同一个病。**触发词要取"当事人在主张什么"，
      不要取"案文里出现过什么"。** 另一个坑：触发词写成 `"扒掉衣服"` 这种
      整齐说法会漏掉「扒掉**乙**衣服」，**取词干**才命中。
- [ ] ⚠️ **两侧门槛余量都很薄** —— 民事 27.0（在库最低 27.78，余量 0.78）；
      刑事 26.5（在库最低 27.67，余量 1.17）。**提问稍换说法就可能掉下去。**
      ⚠️ 且民事侧有个**切不掉的真重叠**：库外「房产赠与公证」53.3 分始终高于门槛
      （它确实挂得上民法典 665 条赠与合同），这不是标定没做好，是部门法边界问题。
      因此 P1-2 那条"差值 ≥5 分"的验收标准**在当前口径下不可达**，
      需要先决定：接受这个重叠，还是给「公证/招标」这类加一条独立的排除规则。
- [ ] ⚠️ **7b 仍是短板，只是不再是"方向性错误"** ——
      早期 3b 实测「地下车库撞死保洁阿姨」只引 `crim_16`（意外事件），
      把客观方面判断写进"犯罪主体"栏，还自相矛盾；换 7b 后明显改善，
      但同一批民事测试里 7b 仍有 4 条不完整（漏肖像权、漏先诉抗辩权），
      刑事侧更弱。**换模型解决的是最刺眼的那一层，不解决全部。**
- [x] ✅ **刑事库不含《刑事诉讼法》** —— 已修：**新增程序档**（见 §0.5 / §5.6）。
      刑诉法 308 条单独成一库，`short` 写「刑事诉讼法」。
      验收案例「我哥被刑拘了能取保候审吗」从**必然拒答**变成 94.4 分过门槛
      （门槛 10.0），召回第 67/68 条取保候审条件。
      ⚠️ 门槛只按 14 条 / 10 条的小样本标定过，**样本偏窄**，
      扩到 50 条规模前只能算初值（见 `PROCEDURE_TUNING`）。
- [x] ✅ **`UNBACKED_CHARGE` 的罪名盲区** —— 已修（2026-09-25）。
      **修法比预期便宜得多**：词表原先只取条文的 `charge` 字段（一条只存一个），
      而**罪名本来就写在正文的【】标记里**，只是没读全。
      第 114 条正文里就有决水/爆炸/投放危险物质/以危险方法危害公共安全，
      词表 **341 → 484**，k14 那条不再漏。**不需要外挂两高《罪名规定》**。

      ⚠️ 关键在于**识别与支撑必须分开**（两个函数，别合并）：
      - **识别**（`verify.mentioned_charges`）要**宽**：正文里出现过的罪名都算，
        才认得出结论里冒出的任何写法。
      - **支撑**（`verify.charge_names`）要**严**，只认条文**自身**的罪名 ——
        刑法有大量**转化犯/援引**写法，那些标记指向的是**别的条文**。
        第 238 条（非法拘禁罪）正文中段就写着【故意伤害罪】【故意杀人罪】，
        那是在说"使用暴力致人伤残的，依照第 234/232 条定罪处罚"，
        而 232 条**根本没被引用**。把这类标记算作支撑，会让一份只引了 238 条、
        却说"构成故意杀人罪"的报告蒙混过关 —— **k04 正是那条真实失败样例**。
        取宽会漏检 k04，取严会漏报 k14，所以只能拆成两个。

      **⚠️ 别再用正则从结论里抽罪名绕过 —— 试过，是灾难**（正则贪婪，
      把「可能构成过失致人死亡罪」整串当罪名，泛称和正常结论全部误报）。
      `is_charge_name()` 原注释里预告的"哪天这条断言会变红"如期发生了，
      测试已就地翻成"应当报出"，并补了反向用例（引 114 条说决水罪**不该**误报）。
- [x] ✅ **模型会把时效算错** —— 已用 `mvp/limitation.py` 兜住（见 §0.6）：
      日期间隔改由**代码**按公历算，报告里单独成段，与模型结论冲突时以代码为准。
      ⚠️ 仍需注意：刑事的**追诉时效**（《刑法》87~89 条）**尚未实现**，
      不能拿民事诉讼时效的口径去套。
- [ ] ⚠️ **输出不可复现** —— 只要请求带了 `format`（JSON Schema → 语法约束解码），
      输出就不可复现（固定 seed + temperature=0.1 连跑 5 次得 5 种输出）。
      **后果：「改前跑一次 vs 改后跑一次」区分不了改动效果和采样噪声。**
      判断任何改动是否有效，只能比 N 次分布（`tools/consistency.py`）。
- [ ] ⚠️ **1.5b 不能用于正式分析**：实测它把法条原文抄进 facts，
      输出撑爆 token 上限，且「要件涵摄」经常拆不出来。只配验链路。
- [ ] 那 11 条劳动合同法/民间借贷规定/民事诉讼法**仍缺 `source` / `effective_from`**
      （见 `data/norms/articles.jsonl` 头部注释），需对照 flk.npc.gov.cn 补全
- [ ] 法条库逐条核对（对照 flk.npc.gov.cn，**这是第一优先级**）
- [ ] 20 个测试案例集（含"通用大模型答错、本系统答对"的时效案例）
- [ ] 阶段二：FastAPI 包装成 HTTP 服务

### 已知环境限制

| 现象 | 原因 | 处理 |
|---|---|---|
| 连 Ollama 报 `502 Bad Gateway` | 系统代理（mitmproxy）拦截，httpx 不读绕过列表 | 已修：`llm.py` 用 `trust_env=False` |
| **库外问题给出错误法律意见** | 检索无相关性门槛，无关条文被喂给弱模型硬编 | 已修：`MIN_RELEVANCE_SCORE` 闸门（见 §0） |
| **虚词顶穿相关性闸门** | BM25 的 IDF 在语料上算；法律文里几乎无「我/了/的」，IDF 畸高，靠虚词就能凑出高分 | 已修：`norms.tokenize()` 过滤虚词与标点 |
| 扩库后核心条文掉出 Top-8 | 库变大→裸 BM25 分数膨胀→固定加权值相对失效 | 需重新标定 `PRIORITY_BOOST`（见 §5.4） |
| `-Search` 在 run.bat 下报参数错误 | run.bat 直通 argparse，只认 `--search` | 已修：两种写法都注册为别名 |
| 敲 `.\scripts\run.ps1` 打开了记事本 | cmd.exe 不认识 .ps1，按关联用记事本打开 | 用 `scripts\run.bat`，或 `powershell -File scripts\run.ps1`（见 §2.3） |
| `run.bat` 报 `'xxx' 不是内部或外部命令` | .bat 存成 UTF-8，cmd 按 GBK 解析，中文注释漏出半截被当命令执行 | 已修：`run.bat` 改为纯 ASCII |
| 打印 ✅ 报 `UnicodeEncodeError: 'gbk'` | 输出重定向时 Python 用 GBK 写 stdout | 已修：`mvp/__init__.py` 切 UTF-8 |
| `setup.ps1` 无输出永久卡住 | 参数名 `$Args` 撞 PowerShell 自动变量，`py` 被裸调用进 REPL | 已修：改名 `$Arguments` |
| `pip install` 报 `PermissionError` | 工作区曾限制新建子目录写入 | 现已恢复正常；仍失败则用 `scripts/bootstrap_deps.py` |
| 裸敲 `python` 无反应 | 系统 PATH 的 `A:\python\python311` 已改名失效，落到 Store 占位程序 | 见 §4.2（需管理员改 Machine PATH，或加用户级 PATH） |
| `pwsh` 命令不存在 | 本机只有 Windows PowerShell 5.1 | 用 `powershell -File ...` |
