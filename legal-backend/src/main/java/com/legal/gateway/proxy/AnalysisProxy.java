package com.legal.gateway.proxy;

import tools.jackson.databind.ObjectMapper;
import com.legal.gateway.config.LegalProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;

/**
 * 把请求转发给 Python 分析服务。**网关侧唯一的"有技术含量"的部分。**
 *
 * <p>设计上刻意什么都不解析：SSE 走字节搬运，同步请求走状态码透传。
 * 所有业务语义都在 Python 那边，这里越笨越好。
 */
@Service
public class AnalysisProxy {

    private static final Logger log = LoggerFactory.getLogger(AnalysisProxy.class);

    private final HttpClient http;
    private final ObjectMapper mapper;
    private final LegalProperties props;

    public AnalysisProxy(HttpClient analysisHttpClient, ObjectMapper mapper, LegalProperties props) {
        this.http = analysisHttpClient;
        this.mapper = mapper;
        this.props = props;
    }

    /**
     * ★ 把 Python 的 SSE 流**按字节**转发给前端。
     *
     * <p><b>为什么不用 {@code SseEmitter}</b>：它要求把 Python 的 SSE 帧解析成事件对象、
     * 再重新成帧发出去。而 SSE 是**用空行分帧**的 —— 解析-重发的过程极易把空行吃掉，
     * 结果是前端拿不到事件边界，表现为"所有事件挤成一坨"或"只收到最后一个"。
     *
     * <p>{@code InputStream.transferTo()} 是字节级搬运，Python 发的分帧**原样保留，零信息损失**。
     *
     * <p>⚠️ 这里**不做任何排队**。排队只应做在真正调 Ollama 的那一层（Python 的
     * {@code asyncio.Semaphore(1)}）。两边都做的话用户会收到两次"排队中"，语义混乱。
     */
    public void proxyStream(Object requestBody, OutputStream out)
            throws IOException, InterruptedException {

        HttpRequest req = HttpRequest.newBuilder(uri("/api/v1/analyse/stream"))
            .header("Content-Type", "application/json")
            .header("Accept", "text/event-stream")
            // ★ 必须 > Python 内部的 LLM 超时(600s)。反过来的话 Java 先切断，
            //   而 Python 还在跑推理 —— 显卡白干。
            .timeout(Duration.ofSeconds(props.proxyTimeoutSeconds()))
            .POST(HttpRequest.BodyPublishers.ofString(
                mapper.writeValueAsString(requestBody), StandardCharsets.UTF_8))
            .build();

        log.debug("转发分析请求到 {}", props.analysisService());
        long t0 = System.nanoTime();
        HttpResponse<InputStream> resp = http.send(req, HttpResponse.BodyHandlers.ofInputStream());
        log.debug("收到响应头 status={} t={}ms", resp.statusCode(),
            (System.nanoTime() - t0) / 1_000_000);

        try (InputStream in = resp.body()) {
            if (resp.statusCode() >= 400) {
                // Python 的错误响应是 JSON。原样转发，别自作聪明包装。
                byte[] raw = in.readAllBytes();
                log.warn("分析服务返回 {}：{}", resp.statusCode(),
                    new String(raw, StandardCharsets.UTF_8));
                out.write(raw);
                out.flush();
                return;
            }

            // ★ 必须**边读边 flush**，不能用 in.transferTo(out)。
            //
            //   transferTo 会一块块地 write，但**中途不 flush**。而 Tomcat 的
            //   ServletOutputStream 默认带 8KB 缓冲 —— 一次分析的 SSE 载荷总共只有
            //   几 KB，于是全部事件都躺在缓冲里，直到响应结束才一起吐给前端。
            //
            //   现象极具误导性：接口返回 200、content-type 也对、事件内容齐全、
            //   连接正常关闭 —— **只有"是不是逐条到达"这一条不满足**。
            //   实测对比（同一问题，同一脚本）：
            //     直连 Python :8000 → mode/retrieved/generating 在 +4.9s 到达
            //     经本网关  :8080 → 全部事件都在 +52.4s（响应结束时）一起到达
            //   《技术栈与实施方案.md》第七章坑 5 讲的就是这个，只是把原因归给了
            //   压缩和反向代理；在**没有**压缩、**没有**反代的情况下，ServletOutputStream
            //   自己的缓冲同样会造成这个后果。
            byte[] buf = new byte[4096];
            int n;
            boolean first = true;
            while ((n = in.read(buf)) != -1) {
                if (first) {
                    // 留一条 debug 级埋点：排查"事件是不是逐条到达"时，
                    // 这个时间戳和前端收到首帧的时间戳一对比就知道卡在哪一层
                    log.debug("读到首块 {} 字节 t={}ms", n, (System.nanoTime() - t0) / 1_000_000);
                    first = false;
                }
                out.write(buf, 0, n);
                out.flush();
            }
        }
    }

    /**
     * 同步转发（给脚本 / 探针用）。
     *
     * <p>★ <b>状态码必须原样透传</b>：Python 的 {@code 422 NOT_COVERED} 是
     * <b>设计如此</b>（红线 2 —— 库外问题必须拒答）。被网关吞成 500 的话，
     * 前端就分不清"库未覆盖"和"真的出错了"，红线 2 的 UI 表达直接失效。
     */
    public ResponseEntity<byte[]> proxySync(Object requestBody, String path)
            throws IOException, InterruptedException {

        HttpRequest req = HttpRequest.newBuilder(uri(path))
            .header("Content-Type", "application/json")
            .timeout(Duration.ofSeconds(props.proxyTimeoutSeconds()))
            .POST(HttpRequest.BodyPublishers.ofString(
                mapper.writeValueAsString(requestBody), StandardCharsets.UTF_8))
            .build();

        HttpResponse<byte[]> resp = http.send(req, HttpResponse.BodyHandlers.ofByteArray());
        return ResponseEntity.status(resp.statusCode())
            .contentType(MediaType.APPLICATION_JSON)
            .body(resp.body());
    }

    /** GET 版同步转发（健康检查用） */
    public ResponseEntity<byte[]> proxyGet(String path)
            throws IOException, InterruptedException {

        HttpRequest req = HttpRequest.newBuilder(uri(path))
            .timeout(Duration.ofSeconds(props.connectTimeoutSeconds() * 2))
            .GET()
            .build();

        HttpResponse<byte[]> resp = http.send(req, HttpResponse.BodyHandlers.ofByteArray());
        return ResponseEntity.status(resp.statusCode())
            .contentType(MediaType.APPLICATION_JSON)
            .body(resp.body());
    }

    private URI uri(String path) {
        return URI.create(props.analysisService() + path);
    }
}
