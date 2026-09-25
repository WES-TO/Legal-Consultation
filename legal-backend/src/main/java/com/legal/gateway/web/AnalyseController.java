package com.legal.gateway.web;

import tools.jackson.databind.JsonNode;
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

import jakarta.servlet.http.HttpServletResponse;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * 分析相关的转发端点。三个都是**直通**，网关不解析请求体。
 *
 * <p>用 {@code JsonNode} 而不是 DTO：请求体的契约由 Python 侧的 pydantic 定义，
 * 网关再定义一遍就是第三处需要同步的地方。转发层不该有业务类型。
 */
@RestController
@RequestMapping("/api/v1")
public class AnalyseController {

    private static final Logger log = LoggerFactory.getLogger(AnalyseController.class);

    private final AnalysisProxy proxy;
    private final ProxyErrorWriter errorWriter;

    public AnalyseController(AnalysisProxy proxy, ProxyErrorWriter errorWriter) {
        this.proxy = proxy;
        this.errorWriter = errorWriter;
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
    public void stream(@RequestBody JsonNode body, HttpServletResponse response)
            throws IOException {

        response.setStatus(HttpServletResponse.SC_OK);
        response.setContentType(MediaType.TEXT_EVENT_STREAM_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.setHeader("Cache-Control", "no-cache");
        // 防反向代理缓冲（Nginx 等）；本机没有反代，但部署时用得上
        response.setHeader("X-Accel-Buffering", "no");

        OutputStream out = response.getOutputStream();
        try {
            proxy.proxyStream(body, out);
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
    public ResponseEntity<byte[]> analyse(@RequestBody JsonNode body) throws Exception {
        return proxy.proxySync(body, "/api/v1/analyse");
    }

    /** 法条库探针。不调模型、秒回 */
    @PostMapping("/search")
    public ResponseEntity<byte[]> search(@RequestBody JsonNode body) throws Exception {
        return proxy.proxySync(body, "/api/v1/search");
    }
}
