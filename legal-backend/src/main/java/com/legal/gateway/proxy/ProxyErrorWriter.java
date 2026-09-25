package com.legal.gateway.proxy;

import tools.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.OutputStream;
import java.net.ConnectException;
import java.net.http.HttpTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 转发失败时，**在 SSE 流里写一个合法的 error 事件**，而不是让连接静默断掉。
 *
 * <p>为什么非要做这件事：如果 Python 没起来，前端只会看到流断了 ——
 * 它分不清"网络抖动"和"分析服务没启动"，只能干等超时或报一个无信息的错。
 * 写一个结构化的 {@code event: error} 出去，前端就知道该提示什么。
 *
 * <p>这也是验证「Python 崩溃时 Java 知道」那条验收的手段。
 */
@Component
public class ProxyErrorWriter {

    private final ObjectMapper mapper;

    public ProxyErrorWriter(ObjectMapper mapper) {
        this.mapper = mapper;
    }

    /** 与 Python 侧的错误码约定保持一致（见前端 types.ts 的 ApiErrorCode） */
    public void writeSseError(OutputStream out, Exception e) throws IOException {
        String code;
        String message;

        if (e instanceof ConnectException) {
            code = "ANALYSIS_SERVICE_DOWN";
            message = "分析服务（Python）未启动。请先运行："
                + "cd \"B:\\demo\\Legal Consultation\" && "
                + ".\\.venv\\Scripts\\python.exe -m uvicorn api:app --port 8000";
        } else if (e instanceof HttpTimeoutException) {
            code = "GATEWAY_TIMEOUT";
            message = "网关转发超时。分析服务可能还在推理，请稍后重试或查看日志。";
        } else {
            code = "GATEWAY_ERROR";
            message = "网关转发失败：" + e.getMessage();
        }

        // 用 LinkedHashMap 而不是 Map.of —— 后者不允许 null 值，
        // 而 e.getMessage() 有时就是 null（NPE 之类），会在这里二次抛异常把错误吞掉。
        Map<String, String> payload = new LinkedHashMap<>();
        payload.put("error", code);
        payload.put("message", message);

        String frame = "event: error\ndata: "
            + mapper.writeValueAsString(payload)
            + "\n\n";
        out.write(frame.getBytes(StandardCharsets.UTF_8));
        out.flush();
    }
}
