package com.legal.gateway.web;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;
import com.legal.gateway.auth.PassphraseAuthFilter;
import com.legal.gateway.proxy.AnalysisProxy;
import com.legal.gateway.proxy.ProxyErrorWriter;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * 分析相关的转发端点。三个都是**直通**，网关不解析请求体。
 *
 * <p>用 {@code JsonNode} 而不是 DTO：请求体的契约由 Python 侧的 pydantic 定义，
 * 网关再定义一遍就是第三处需要同步的地方。转发层不该有业务类型。
 *
 * <p>⚠️ <b>唯一的例外是 {@code user}</b>（见 {@link #withUser}）：它是<b>归属</b>，
 * 不是业务字段。网关必须解出口令身份并<b>覆盖</b>写进去，否则报告隔离就形同虚设。
 */
@RestController
@RequestMapping("/api/v1")
public class AnalyseController {

    private static final Logger log = LoggerFactory.getLogger(AnalyseController.class);

    private final AnalysisProxy proxy;
    private final ProxyErrorWriter errorWriter;
    private final ObjectMapper mapper;

    public AnalyseController(AnalysisProxy proxy, ProxyErrorWriter errorWriter,
                             ObjectMapper mapper) {
        this.proxy = proxy;
        this.errorWriter = errorWriter;
        this.mapper = mapper;
    }

    /**
     * ★ 前端主接口。
     *
     * <p><b>为什么直接拿 {@code HttpServletResponse} 写，而不是返回
     * {@code ResponseEntity<StreamingResponseBody>}</b> —— 这是实测踩出来的：
     *
     * <p>先前用的是「标准写法」{@code ResponseEntity<StreamingResponseBody>}，
     * 结果**所有 SSE 事件都在响应结束时（约 54 秒）一起到达前端**，阶段进度条形同虚设。
     * 但埋点显示网关**在 4.6 秒时就已经从 Python 读到首块、并且 write + flush 了**：
     *
     * <pre>
     * [埋点] 读到首块 115 字节                t=4609ms
     * [埋点] 已转发第 1 块（115 字节）        t=4610ms
     * </pre>
     *
     * <p>也就是说 flush 调用发生了，却没有传导到 Tomcat —— 中间隔着 Spring 的响应包装，
     * 连**响应头都是到响应结束才发出去**（客户端 60 秒内收不到响应头，直接超时）。
     * 换成直接写 servlet 的 OutputStream 之后，flush 一路到 socket。
     *
     * <p>⚠️ 仍然**不用 {@code SseEmitter}**：它要解析再重新成帧，会吃掉 SSE 的空行分帧。
     */
    @PostMapping(value = "/analyse/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public void stream(@RequestBody JsonNode body, HttpServletRequest request,
                       HttpServletResponse response)
            throws IOException {

        response.setStatus(HttpServletResponse.SC_OK);
        response.setContentType(MediaType.TEXT_EVENT_STREAM_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.setHeader("Cache-Control", "no-cache");
        // 防反向代理缓冲（Nginx 等）；本机没有反代，但部署时用得上
        response.setHeader("X-Accel-Buffering", "no");

        OutputStream out = response.getOutputStream();
        try {
            proxy.proxyStream(withUser(body, request), out);
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
            log.warn("SSE 转发被中断");
        } catch (Exception e) {
            log.error("SSE 转发失败", e);
            // ★ 不能让连接静默断掉 —— 要给前端一个它能解析的 error 事件
            errorWriter.writeSseError(out, e);
        } finally {
            out.flush();
        }
    }

    /** 同步版（给脚本用）。状态码原样透传 —— 422 NOT_COVERED 不能被吞成 500 */
    @PostMapping("/analyse")
    public ResponseEntity<byte[]> analyse(@RequestBody JsonNode body,
                                          HttpServletRequest request) throws Exception {
        return proxy.proxySync(withUser(body, request), "/api/v1/analyse");
    }

    /** 法条库探针。不调模型、秒回 —— <b>不落报告，因此不需要归属</b> */
    @PostMapping("/search")
    public ResponseEntity<byte[]> search(@RequestBody JsonNode body) throws Exception {
        return proxy.proxySync(body, "/api/v1/search");
    }

    /**
     * 文档解析（PDF / Markdown / txt / docx）→ 清洗后的正文。
     * 转给 Python 的 /extract；网关只透传，不碰文件内容。
     * ★ 不走 withUser：解析不落报告、不写审计，无需归属。
     */
    @PostMapping("/extract")
    public ResponseEntity<byte[]> extract(@RequestBody JsonNode body) throws Exception {
        return proxy.proxySync(body, "/api/v1/extract");
    }

    /**
     * ★ 把网关解出的身份<b>覆盖</b>写进转发体 —— <b>这是报告归属的唯一来源</b>。
     *
     * <p>为什么是覆盖而不是"缺了才补"：请求体是客户端给的，客户端能往里面写任何
     * {@code user}。只要允许"缺了才补"，任何人都能自称别人、把报告挂到别人名下
     * （或反过来把自己的报告藏进别人的列表）。所以顺序永远是
     * 「先删掉客户端写的 → 再写入 attribute 里解出来的」。
     *
     * <p>闸门关着（{@code legal.auth.enabled: false}）时 attribute 为空，此时
     * <b>只删不写</b>：审计里于是没有 {@code user} 字段，报告回到改造前的
     * "全量可见"形态 —— 与 {@code application.yml} 里那句"改 false 就回到改造前"
     * 是同一件事，不能出现"闸门关了，客户端却能自己盖归属"的中间态。
     *
     * <p>⚠️ 不要改成"仅在有 {@code legal.auth} 时才对 {@code /analyse} 生效"：
     * {@code /search} 不落盘、不需要归属，{@code /analyse} 与 {@code /analyse/stream}
     * 两条路径都必须走这里，漏掉任何一条就会出现"SSE 产出的报告没有归属、
     * 同步端点产出的有"这种半拉子状态。
     *
     * <p>包级可见（而不是 private）只为让 {@code AnalyseControllerTest} 能直接打
     * "覆盖语义"这一条 —— 它是报告隔离里唯一一处防伪的代码，必须写死。
     */
    ObjectNode withUser(JsonNode body, HttpServletRequest request) {
        ObjectNode node = body != null && body.isObject()
            ? (ObjectNode) body
            // 正常不会发生（pydantic 会拒），但不能因此把请求体换成 null 发下去 ——
            // 让 Python 用它自己的 422 去说"请求体不是对象"，网关不替它下判断。
            : mapper.createObjectNode();
        node.remove("user");
        String user = PassphraseAuthFilter.currentUser(request);
        if (user != null) {
            node.put("user", user);
        }
        return node;
    }
}
