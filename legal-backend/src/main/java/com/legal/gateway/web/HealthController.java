package com.legal.gateway.web;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import com.legal.gateway.config.LegalProperties;
import com.legal.gateway.proxy.AnalysisProxy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 三服务聚合健康检查：**网关自己 + Python 分析服务 + Ollama**。
 *
 * <p>Ollama 的状态由 Python 上报（只有它连 Ollama），所以这里只需再问一次 Python。
 *
 * <p>★ <b>Python 挂掉时这个接口也必须能正常返回</b>（结构化的 {@code ok:false}），
 * 而不是抛异常变成 500。否则系统状态页在"出问题的时候"恰好打不开 —— 那正是最需要它的时候。
 */
@RestController
@RequestMapping("/api/v1")
public class HealthController {

    private static final Logger log = LoggerFactory.getLogger(HealthController.class);

    private final AnalysisProxy proxy;
    private final ObjectMapper mapper;
    private final LegalProperties props;

    @Value("${server.port:8080}")
    private int port;

    public HealthController(AnalysisProxy proxy, ObjectMapper mapper, LegalProperties props) {
        this.proxy = proxy;
        this.mapper = mapper;
        this.props = props;
    }

    @GetMapping("/health")
    public ResponseEntity<Map<String, Object>> health() {
        Map<String, Object> out = new LinkedHashMap<>();
        // 我自己活着 —— 能执行到这一行就是证据
        out.put("gateway", Map.of(
            "ok", true,
            "port", port,
            "service", "legal-gateway"
        ));

        boolean analysisOk = false;
        try {
            ResponseEntity<byte[]> r = proxy.proxyGet("/api/v1/health");
            JsonNode body = mapper.readTree(r.getBody());
            analysisOk = body.path("ok").asBoolean(false);
            out.put("analysis", body);
        } catch (Exception e) {
            log.warn("分析服务健康检查失败：{}", e.toString());
            Map<String, Object> down = new LinkedHashMap<>();
            down.put("ok", false);
            down.put("error", e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage());
            down.put("host", props.analysisService());
            // ★ 启动命令必须写明 --host 127.0.0.1：这个服务**没有鉴权**，
            //   而 uvicorn 的默认绑定是 0.0.0.0。把默认值留在这里，等于哪天
            //   uvicorn 改一次默认地址，就会静默地把整条分析链路和 2085 条法条
            //   暴露到局域网上 —— 而这段提示正是别人照着敲的那一份。
            down.put("hint", "先启动 Python 分析服务（推荐用一键脚本 scripts\\start-all.bat）。"
                + "手动起的话：cd \"B:\\demo\\Legal Consultation\" && "
                + ".\\.venv\\Scripts\\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000");
            out.put("analysis", down);
        }

        out.put("ok", analysisOk);
        return ResponseEntity.ok(out);
    }
}
