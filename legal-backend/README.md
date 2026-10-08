# legal-backend · Java 网关

法律咨询系统的**唯一对外入口**。架构：

```
浏览器 → 本网关(:8080) → Python 分析服务(:8000) → Ollama(:11434)
```

它只做三件事：**转发字节、聚合健康、读文件**。
所有业务逻辑（BM25 检索、规则引擎、校验闸门、渲染）都在 Python 侧
（`B:\demo\Legal Consultation\api.py` + `mvp/`）。

---

## 跑起来

**推荐：一键脚本**（Python + 网关，Ollama 只检测不启停）

```powershell
powershell -ExecutionPolicy Bypass -File B:\demo\scripts\start-all.ps1
# 或直接双击 B:\demo\scripts\start-all.bat
# 停止：scripts\stop-all.ps1
```

它做的事：检测 Ollama → 起 Python（`--host 127.0.0.1`）→ 起网关（`java -jar`），
各自等健康检查通过再往下走。已经在跑的端口会跳过而不是重复起；
**8080 上如果有别人的进程，它会指出来而不去杀**。

**手动**（要单独调试某一层时用）：

```powershell
# 1) Ollama —— 只检测不启停；要启动用它自己的脚本
powershell -ExecutionPolicy Bypass -File "B:\demo\Legal Consultation\scripts\start-ollama.ps1"

# 2) Python 分析服务（--host 不能省，理由见下面「对外的边界」）
cd "B:\demo\Legal Consultation"
.\.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000

# 3) 本网关 —— 用 java -jar，**不要用 mvn spring-boot:run**
cd B:\demo\legal-backend
mvn -DskipTests package
java -jar target\gateway-1.0.0.jar
```

⚠️ **Python 服务别加 `--reload`**。它是「reloader 父进程 + worker 子进程」两层，
杀父进程不会杀子进程，会出现**端口还占着、`netstat` 报的 PID 却已经不存在**的怪象
（排查时白花时间）。本机已经遇到过一次。另外 reloader 盯的是整个目录树，
而本项目**每落一份报告都要写 `out/` 和 `logs/`** —— 表现是"分析到一半服务重启了"。

⚠️ **网关用 `java -jar`，不要用 `mvn spring-boot:run`**。后者会 fork 一个子 JVM，
`mvn` 自己只是前台壳子：按进程名杀很容易只杀掉壳子，留下真正占着 8080 的子进程。
`java -jar` 就是一个进程，PID 直接和端口对得上。

---

## 对外的边界（防火墙）

`application.yml` **没有配 `server.address`，所以 Spring Boot 默认绑 `0.0.0.0`** ——
网关是**监听所有网卡**的，局域网里任何人都能连上 8080。
（《模型路线与部署方案》§6.2 那张表里写的"8080 默认不对外"是**错的**，
`netstat` 一看便知：`TCP 0.0.0.0:8080 ... LISTENING`。这里更正。）

所以要不要给别人用、开哪道口子，**由防火墙决定**，不是由默认值决定：

| 端口 | 服务 | 防火墙 | 为什么 |
|---|---|---|---|
| **8080** | Java 网关 | ✅ **只开这一个** | 唯一入口。它有口令闸门 + 报告按人隔离，是三件里唯一有访问控制的 |
| 8000 | Python 分析服务 | ❌ **绝对不要开** | **零鉴权**，谁连上谁就能直接跑分析、读法条库；而且它绕过网关的归属过滤，报告接口直接返回全部历史 |
| 11434 | Ollama | ❌ **绝对不要开** | Ollama 的 HTTP API 不仅能跑推理，还能**列出、拉取、删除模型**，且没有任何鉴权。开了等于把模型目录交给全网 |

放行 8080（管理员 PowerShell，**只为局域网**；公网请走反代 + HTTPS，见方案 §6.3 方案 C）：

```powershell
New-NetFirewallRule -DisplayName "法律咨询网关 8080" -Direction Inbound `
  -Protocol TCP -LocalPort 8080 -Action Allow -Profile Private
```

> ⚠️ `-Profile Private` 是**故意**的：`Any` 会连"公用网络"一起放行 ——
> 咖啡馆的 Wi-Fi 被 Windows 判成公用网络时，这个口子照样开着。
> 而报告里装的是真实案情（见下面"本地仓库提醒"上头那条），不是演示数据。

---

## 接口

| 接口 | 说明 |
|---|---|
| `POST /api/v1/analyse/stream` | **前端主接口**，SSE 字节透传 |
| `POST /api/v1/analyse` | 同步分析，给脚本用 |
| `POST /api/v1/search` | 法条库探针，不调模型、秒回 |
| `GET  /api/v1/health` | 三服务聚合（**免鉴权**：没登录时就该能判断"是服务没起还是口令不对"） |
| `GET  /api/v1/auth/whoami` | 当前身份。**刻意不免鉴权** —— 它本身就是"这个口令对不对"的探针 |
| `GET  /api/v1/models` | 可用模型清单（前端下拉的数据源）。**纯转发给 Python，网关不自己算** |
| `GET  /api/v1/reports` | 历史报告列表（读 `out/` + `logs/audit.jsonl`），**按归属过滤** |
| `GET  /api/v1/reports/{name}` | 报告正文。别人的报告返 **404 而不是 403** |
| `GET  /api/v1/norms` | 法条库浏览（前端 `NormsView.vue` 已消费）⚠️ **字面筛选，不是检索** |
| 其余非 `/api` 路径 | 前端产物 + SPA 路由回退 |

**报告与法条库在网关侧直接读文件，不转发给 Python** —— 这样
**Python 挂掉时历史记录页照样能用**（出问题时用户往往正是要回去翻历史）。

> ⚠️ `/api/v1/norms` 是**字面筛选**（条号 + 正文 + 法规名 + 罪名 + tags 的子串匹配），
> **不是检索**：没有分词、没有同义词扩展、没有加权、没有门槛。
> 真正的检索在 Python 侧 `POST /api/v1/search`。前端页面上写明了这个区别。
>
> 搜索**必须带上 `tags`**：tags 里装的正是"用户会说的口语词"。
> 实测 `crim_133` 的 tags 含「车祸」，而它**正文里没有这两个字** ——
> 早先只搜 `no + text` 时，浏览页搜「车祸」返回 0 条，
> 明明库里就有那条规定。tags 就是为这种情形存在的，不搜它等于废掉了这层设计。

---

## ⚠️ 六个踩出来的坑（与《技术栈与实施方案.md》的写法有出入）

### 1. `ResponseEntity<StreamingResponseBody>` 会缓冲 —— **必须直接写 `HttpServletResponse`**

文档步骤 3.2 推荐用 `StreamingResponseBody` + `InputStream.transferTo()`。
**实测下来 SSE 完全不流**：所有事件在响应结束时（约 54 秒）一起到达前端，阶段进度条形同虚设。

埋点定位（这是关键，否则会误怪 Python）：

```
[埋点] 读到首块 115 字节        t=4609ms   ← 网关 4.6 秒就从 Python 读到了
[埋点] 已转发第 1 块 t=4610ms              ← 立刻 write + flush
[埋点] 已转发第 4 块 t=53833ms             ← 第 4 块却是响应结束时
```

**网关确实在 4.6 秒就 flush 了，但 flush 传导不到 Tomcat** —— 中间隔着 Spring 的响应包装，
连**响应头都推迟到响应结束才发**（客户端 60 秒内收不到响应头，直接读超时）。

**正解**：控制器方法直接收 `HttpServletResponse`、写它的 `getOutputStream()`。
不要 `ResponseEntity<StreamingResponseBody>`，也不要 `SseEmitter`
（后者要解析再重新成帧，会吃掉 SSE 的空行分帧）。

### 2. Spring Boot 4 用的是 **Jackson 3**，包名换了

`com.fasterxml.jackson.databind` → **`tools.jackson.databind`**。
异常类型也变了：Jackson 3 的方法抛**非受检**的 `tools.jackson.core.JacksonException`，
所以 `catch (IOException)` 会编译不过（"异常从未被抛出"）。

### 3. 相对路径绑不到 `Path` 类型

`legal.out-dir: "../Legal Consultation/out"` 绑到 `java.nio.file.Path` 会失败：

```
The resource path [/../Legal Consultation/out] has been normalized to [null] which is not valid
```

Spring 把字符串当**资源路径**处理，`..` 归一化后变 `null`。
**正解**：`LegalProperties` 的路径字段用 `String` 接，再在 `outDirPath()` 这类访问器里转 `Path`。
既绕开这个坑，又保留了相对路径的可移植性。

### 4. 超时方向不能反

`legal.proxy-timeout-seconds: 660` **必须大于** Python 的 `LEGAL_LLM_TIMEOUT`（600 秒）。
反过来的话 Java 先断连，而 Python 还在烧 GPU —— 显卡白干。

⚠️ 加了排队之后，这 660 秒**还要覆盖排队时间**：单次约 35 秒的话，
最多约 17 个人排队就顶到上限了。真到那个规模得先调这个值，否则用户会被网关先掐断。

### 5. SPA 回退会漏掉 `/report/xxx.md` —— 只在"产物进了 jar"之后才暴露

`SpaForwardConfig` 的回退正则刻意排除带点的路径（否则静态资源找不到时会被悄悄换成
index.html，前端拿一坨 HTML 当 JS 解析）。**但报告详情页的地址就是
`/report/20260922-205920.md`** —— 名字来自落盘文件名，它带点。
于是这个地址在打包后**刷新或转发给别人就是 404**。

开发期看不出来：Vite dev server 对任何路径都回退，只有真的从 jar 里托管才会现形。
**正解**：给 `/report/**` 单独开一条回退（`SpaForwardConfig` 里那行），
而**不是**去放宽通用正则 —— 那等于同时放开了所有静态资源的失配路径。
`SpaForwardTest` 是这件事的回归网。

### 6. Spring Boot 4 把测试自动配置拆出去了

`@AutoConfigureMockMvc` 从 `org.springframework.boot.test.autoconfigure.web.servlet`
挪到了 `org.springframework.boot.webmvc.test.autoconfigure`，而且**不再随
`spring-boot-starter-test` 传递** —— 要在 pom 里单独加 test 作用域的
`spring-boot-webmvc-test`，否则编译不过（`找不到符号`）。
网上抄来的 import 一律失效。

---

## 验证结果（2026-09-25 实测）

| 项 | 结果 |
|---|---|
| `mvn clean package` | ✅ |
| JUnit（路径穿越防护 4 项） | ✅ |
| 健康聚合 | ✅ Ollama 模型列表 + 民事 1271 / 刑事 506 + 门槛 27.0 / 26.5 |
| 探针透传（在库） | ✅ `top_score 77.3 / threshold 27.0` |
| 探针透传（库外） | ✅ `top_score 4.9 / gap 22.1`（与文档预期一致） |
| **红线 2：422 不被吞** | ✅ 库外问题经网关仍返 **422**，与直连 Python 一致，**没变成 500** |
| **SSE 逐条到达** | ✅ mode/retrieved/generating 在 **+4.36s**，verifying/done 在 +47.7s |
| **Python 停掉时降级** | ✅ SSE 收到 `event: error` + `ANALYSIS_SERVICE_DOWN`（0.36s 快速失败）；健康检查返 200 + `ok:false` + 可操作提示。**都不是静默断流** |
| 路径穿越防护 | ✅ 未吐 audit 内容 |
| Python 侧回归 | ✅ 143 项全绿 |

### 2026-10-08 实测（S1.2 / S1.3 / S1.4 之后）

| 项 | 结果 |
|---|---|
| `mvn test` | ✅ **16 项全绿**（路径穿越 4 + 归属 5 + 转发体归属 4 + SPA 回退 3） |
| 口令闸门 | ✅ 无口令/错口令 401；`/health` 免鉴权 200；非 `/api` 路径不鉴权 |
| **归属覆盖语义** | ✅ 客户端自填 `"user":"奸细"`，转发出去的是网关解出的身份（同步 + SSE 两条路都验了） |
| 报告隔离 | ✅ 甲只见「自己的 + 无归属旧记录」；取乙的报告 **404**（不是 403）；`share-legacy-reports:false` 时只见自己的；分页 `total` 正确 |
| 闸门关掉后 | ✅ 回到改造前形态：全量可见、`whoami` 200 且 `authenticated:false`、客户端自填的 `user` 被删掉 |
| **排队可见性** | ✅ 第二个请求在 **+1.0s 就收到 `queued`**（ahead=1 / eta=90s），而不是干等到最后；首个 `done` 早于第二个 `generating`，串行没被破坏 |
| **排队中途断开** | ✅ 计数归零、**信号量没有多出许可**（断开后两个请求仍严格串行）——`tests/test_queue.py` 把这条钉死了 |
| SPA 全路由 | ✅ `/` `/consult` `/history` `/norms` `/probe` `/system` `/report` **以及** `/report/xxx.md` 全部回退到 index.html |
| 静态资源不被吞 | ✅ `/assets/nope.js` 仍是 404，没被换成 index.html |
| 一键脚本 | ✅ `start-all.bat` 起两个服务并各自等到健康；停掉 8080/8000 上的**本项目**进程，**完全没碰**同期占着 8080 的无关 Tomcat 与 11434 |

### 2026-10-08 第 2 阶段（接入云侧）实测

⚠️ **本机没有 `DEEPSEEK_API_KEY`**，所以下面全是**桩服务**验的（本机起一个冒充
`/chat/completions` 的服务，把 `DEEPSEEK_BASE_URL` 指过去）。真要真云的几条没打勾。

| 项 | 结果 |
|---|---|
| 请求体形状 | ✅ 非思考档发 `thinking:{type:disabled}`、`response_format:json_object`、`max_tokens`；**不夹带** `num_ctx`/`keep_alive`/`options`/`seed`（云端不认） |
| 提示词 | ✅ 内嵌 Schema + 形状示例，**含 "json" 字样**（官方硬要求，缺了模型可能输出空白直到撞上限） |
| `user_id` | ✅ 发的是 `sha256(人名)` 前 16 位；人名本身不出本机 |
| `finish_reason` | ✅ `length`→`TruncatedError`（复用既有重试）；`content_filter`→普通错误（**不**回落，重试无意义）；`insufficient_system_resource`/`aborted`→可回落 |
| 空 content | ✅ 当**可重试**处理（官方已知问题），实测重试后成功 |
| 429 | ✅ 退避重试后成功 |
| 402 | ✅ 重试耗尽 → **回落本地**，且 `meta.degraded` 与**报告头**都写明"已降级" |
| 云端+本地都失败 | ✅ 两条原因**一起报**（只报"连不上 Ollama"会把人引去启 Ollama，而真因是云端那条） |
| 401 | ✅ 错误信息里**不含 key**（只带 key 的 sha256 前 8 位便于核对） |
| 缺必需字段 | ✅ 本地结构校验拦下（云端只保证是合法 JSON，不保证合我们的 Schema） |
| 并发拆分 | ✅ 本地 4s / 云端 0.3s 同时打：云端 **1.4s 就进入生成**，本地那一路 **5.8s 才结束**——云端没有被排队挡住 |
| `/api/v1/models` | ✅ 经网关（带口令）返回完整目录；不带口令 **401** |
| 审计 | ✅ 每条都带 `provider` / `prompt_tokens` / `completion_tokens`；云端另带 `reasoning_tokens` / `cache_hit_tokens` |

---

## 还没做

- ~~**前端默认指向 8080**~~ ✅ 已完成（2026-09-25）：`vite.config.ts` 的
  默认 target 已从 8000 改为 8080。网关验证通过后按原计划切换。
  要绕过网关直连 Python 时：`set VITE_API_TARGET=http://127.0.0.1:8000 && npm run dev`。
  前端同时把网关的 `error` 字段（如 `ANALYSIS_SERVICE_DOWN`）单独存进
  `errorCode` 并在界面上显示 —— 只显示 message 的话，"分析服务没启动"
  和"网络抖动"在界面上长得一样，处置却完全不同。
- ~~**前端产物进 `static/`**~~ ✅ 已完成（2026-10-08）：`B:\demo\scripts\build-frontend.ps1`
  构建并复制。**独立脚本，不挂 Maven 生命周期** —— 挂上去之后 `mvn package`
  就依赖 Node，一台只装了 JDK 的机器连"改一行 Java"都做不了。
- ~~**一键启动脚本**~~ ✅ 已完成（2026-10-08）：`B:\demo\scripts\start-all.ps1` /
  `stop-all.ps1`（+ ASCII-only 的 `.bat` 薄壳）。Ollama 只检测不启停；
  按端口找 PID，且**确认命令行确实是本项目才动手**。
- **`ProcessBuilder` 拉起 Python**（方案步骤 6 的后半）：现在还是由
  `start-all.ps1` 分开拉起两个进程。要不要并进网关由它自己拉起，取决于
  "Python 崩了要不要自动重启"这个还没定的问题 —— 没定就不要做。
- **`JAVA_HOME` 未设**：不影响（PATH 里有 JDK 25 绝对路径，Maven 自己找得到）。

## 本地仓库提醒

`D:\Java Component\local repository\Qnan7\.m2\repository` 里
`spring-boot-starter-parent:4.1.0` 和 `starter-test:4.1.0` 有缓存，
但 **`starter-web:4.1.0` 和 `starter-validation` 当初没有**，首次构建是联网下的。
《技术栈与实施方案.md》说"几乎不用下载"只对了一半。
