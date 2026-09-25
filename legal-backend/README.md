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

```powershell
# 前置：Ollama 和 Python 分析服务
powershell -ExecutionPolicy Bypass -File "B:\demo\Legal Consultation\scripts\start-ollama.ps1"
cd "B:\demo\Legal Consultation"; .\.venv\Scripts\python.exe -m uvicorn api:app --port 8000

# 本网关
cd B:\demo\legal-backend
mvn spring-boot:run
```

⚠️ **Python 服务别加 `--reload`**。它是「reloader 父进程 + worker 子进程」两层，
杀父进程不会杀子进程，会出现**端口还占着、`netstat` 报的 PID 却已经不存在**的怪象
（排查时白花时间）。本机已经遇到过一次。

---

## 接口

| 接口 | 说明 |
|---|---|
| `POST /api/v1/analyse/stream` | **前端主接口**，SSE 字节透传 |
| `POST /api/v1/analyse` | 同步分析，给脚本用 |
| `POST /api/v1/search` | 法条库探针，不调模型、秒回 |
| `GET  /api/v1/health` | 三服务聚合 |
| `GET  /api/v1/reports` | 历史报告列表（读 `out/` + `logs/audit.jsonl`） |
| `GET  /api/v1/reports/{name}` | 报告正文 |
| `GET  /api/v1/norms` | 法条库浏览（前端 `NormsView.vue` 已消费）⚠️ **字面筛选，不是检索** |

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

## ⚠️ 四个踩出来的坑（与《技术栈与实施方案.md》的写法有出入）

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

---

## 还没做

- ~~**前端默认指向 8080**~~ ✅ 已完成（2026-09-25）：`vite.config.ts` 的
  默认 target 已从 8000 改为 8080。网关验证通过后按原计划切换。
  要绕过网关直连 Python 时：`set VITE_API_TARGET=http://127.0.0.1:8000 && npm run dev`。
  前端同时把网关的 `error` 字段（如 `ANALYSIS_SERVICE_DOWN`）单独存进
  `errorCode` 并在界面上显示 —— 只显示 message 的话，"分析服务没启动"
  和"网络抖动"在界面上长得一样，处置却完全不同。
- **打包成一个 jar**（方案步骤 6）：前端产物进 `static/`、`ProcessBuilder` 拉起 Python。
- **`JAVA_HOME` 未设**：不影响（PATH 里有 JDK 25 绝对路径，Maven 自己找得到）。

## 本地仓库提醒

`D:\Java Component\local repository\Qnan7\.m2\repository` 里
`spring-boot-starter-parent:4.1.0` 和 `starter-test:4.1.0` 有缓存，
但 **`starter-web:4.1.0` 和 `starter-validation` 当初没有**，首次构建是联网下的。
《技术栈与实施方案.md》说"几乎不用下载"只对了一半。
