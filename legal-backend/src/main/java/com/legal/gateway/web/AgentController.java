package com.legal.gateway.web;

import com.legal.gateway.auth.PassphraseAuthFilter;
import com.legal.gateway.config.AgentProperties;
import com.legal.gateway.db.ChatRepository;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 法律智能体：桌宠点开的会话。
 *
 * <p><b>与主分析流程的关系</b>：完全独立。它不检索法条库、不过校验闸门、
 * 不落报告，只是把对话发给 DeepSeek 并取回回答。所以它有自己的配额
 * （{@link AgentProperties#dailyLimit}），不占用全局云端熔断的额度。
 *
 * <p><b>法律领域的边界</b>：靠系统提示词约束。模型被要求对非法律问题明确拒绝，
 * 对法律问题也只给一般性指引（不替代律师）——这与全站的免责口径一致。
 */
@RestController
@RequestMapping("/api/v1/agent")
public class AgentController {

    private static final Logger log = LoggerFactory.getLogger(AgentController.class);

    /** 系统提示词。**领域边界靠它守住**，改之前想清楚会不会让模型变成万能问答。 */
    private static final String SYSTEM_PROMPT = """
        你是「乐宇法宝」的法律智能助手，只回答中国大陆法律相关的问题。

        规则（必须严格遵守）：
        1. 只回答法律问题：民事、刑事、行政、劳动、婚姻家庭、合同、侵权、程序等。
        2. 遇到与法律无关的问题（写代码、闲聊八卦、情感咨询、医学诊断、投资建议等），
           礼貌说明"我只能回答法律相关问题"，并把话题引回法律。不要强行作答。
        3. 不确定法条原文时，明确说"请以法条原文为准"，绝不编造条号或原文。
        4. 回答要具体、可操作，但必须提醒：本回答仅供参考，不构成正式法律意见，
           复杂个案请咨询执业律师。
        5. 语言使用简体中文，简洁清晰，避免冗长。

        你的定位是"先帮你判断这是什么性质的纠纷、该走什么途径"的向导，
        不是替律师出具意见书。
        """;

    private final AgentProperties props;
    private final ObjectProvider<ChatRepository> chatRepo;
    private final ObjectMapper mapper;
    private final HttpClient http;

    public AgentController(AgentProperties props, ObjectProvider<ChatRepository> chatRepo,
                           ObjectMapper mapper, HttpClient analysisHttpClient) {
        this.props = props;
        this.chatRepo = chatRepo;
        this.mapper = mapper;
        this.http = analysisHttpClient;
    }

    private ChatRepository repo() {
        ChatRepository r = chatRepo.getIfAvailable();
        return r != null && r.tableReady() ? r : null;
    }

    private String me(HttpServletRequest req) {
        return PassphraseAuthFilter.currentUser(req);
    }

    /** 会话状态：剩余次数 + 历史消息。打开抽屉时调一次。 */
    @GetMapping("/state")
    public ResponseEntity<?> state(HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        ChatRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "智能体暂不可用");
        LocalDate today = LocalDate.now();

        int used = r.used(user, today);
        int limit = props.dailyLimit();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("configured", props.configured());
        out.put("dailyLimit", limit);
        out.put("used", used);
        out.put("remaining", limit <= 0 ? null : Math.max(0, limit - used));
        out.put("messages", r.recent(user, 50));
        return ResponseEntity.ok(out);
    }

    public record ChatBody(String message) {}

    @PostMapping("/chat")
    public ResponseEntity<?> chat(@RequestBody(required = false) ChatBody body, HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        ChatRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "智能体暂不可用");
        if (!props.configured()) {
            return error(HttpStatus.SERVICE_UNAVAILABLE, "智能体未配置（缺少 DEEPSEEK_API_KEY）");
        }

        String text = body == null || body.message() == null ? "" : body.message().trim();
        if (text.isEmpty()) return error(HttpStatus.BAD_REQUEST, "消息不能为空");
        if (text.length() > 2000) return error(HttpStatus.BAD_REQUEST, "单条消息最多 2000 字");

        int limit = props.dailyLimit();
        LocalDate today = LocalDate.now();

        // ★ 原子占用一次配额。用 UPDATE ... WHERE used_count < limit 完成"检查+自增"，
        //   并发下也不会突破上限；配额在独立表里，清空对话不影响它。
        if (limit > 0 && !r.tryConsume(user, today, limit)) {
            int used = r.used(user, today);
            Map<String, Object> err = new LinkedHashMap<>();
            err.put("error", "QUOTA_EXCEEDED");
            err.put("message", "今天的对话次数已用完（" + limit + " 次/天），明天再来吧。");
            err.put("dailyLimit", limit);
            err.put("used", used);
            return ResponseEntity.status(HttpStatus.TOO_MANY_REQUESTS).body(err);
        }

        // 先落用户消息
        r.append(user, "user", text);

        String answer;
        try {
            answer = callDeepSeek(r.recent(user, 20));
        } catch (Exception e) {
            log.warn("智能体调用失败：{}", e.toString());
            // ★ 调用失败就退还这一次 —— 模型没跑成功、没花钱，不该让用户白扣次数。
            //   （原设计"失败也算一次"是为了防刷，但失败拿不到任何回答，
            //     不存在"刷"的收益，反而是白白惩罚用户。）
            if (limit > 0) r.release(user, today);
            return error(HttpStatus.BAD_GATEWAY, "智能体暂时无法回答，请稍后再试");
        }

        r.append(user, "assistant", answer);
        int newUsed = limit > 0 ? r.used(user, today) : 0;
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("reply", answer);
        out.put("used", newUsed);
        out.put("dailyLimit", limit);
        out.put("remaining", limit <= 0 ? null : Math.max(0, limit - newUsed));
        return ResponseEntity.ok(out);
    }

    /** 清空自己的对话记录（不退还已用次数——次数是"发生过"的事实）。 */
    @DeleteMapping("/history")
    public ResponseEntity<?> clear(HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        ChatRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "智能体暂不可用");
        r.clear(user);
        return ResponseEntity.ok(Map.of("cleared", true));
    }

    /** 删除自己的<b>单条</b>对话（软删除；删提问会连带删该轮回答）。 */
    @DeleteMapping("/history/{id}")
    public ResponseEntity<?> deleteOne(@PathVariable long id, HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        ChatRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "智能体暂不可用");
        int n = r.userDeleteOne(user, id);
        if (n == 0) return error(HttpStatus.NOT_FOUND, "没有这条记录");
        return ResponseEntity.ok(Map.of("id", id, "deleted", n));
    }

    /** 组装发给模型的 messages（系统提示词 + 最近若干轮历史）。 */
    private List<Map<String, String>> buildMessages(List<Map<String, Object>> history) {
        List<Map<String, String>> messages = new ArrayList<>();
        messages.add(Map.of("role", "system", "content", SYSTEM_PROMPT));
        for (Map<String, Object> m : history) {
            String role = String.valueOf(m.get("role"));
            String content = String.valueOf(m.get("content"));
            if (("user".equals(role) || "assistant".equals(role)) && !content.isBlank()) {
                messages.add(Map.of("role", role, "content", content));
            }
        }
        return messages;
    }

    /** 组装请求体。stream=true 时要求上游逐块返回。 */
    private Map<String, Object> buildPayload(List<Map<String, Object>> history, boolean stream) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("model", props.model());
        payload.put("messages", buildMessages(history));
        payload.put("max_tokens", props.maxTokens());
        payload.put("temperature", 0.3);
        payload.put("stream", stream);
        return payload;
    }

    /** 调 DeepSeek 的 /chat/completions（非流式，保留给旧的 /chat 端点）。 */
    private String callDeepSeek(List<Map<String, Object>> history) throws Exception {
        HttpRequest request = HttpRequest.newBuilder(
                URI.create(props.baseUrl() + "/chat/completions"))
            .header("Content-Type", "application/json")
            .header("Authorization", "Bearer " + props.apiKey())
            .timeout(Duration.ofSeconds(props.timeoutSeconds()))
            .POST(HttpRequest.BodyPublishers.ofString(
                mapper.writeValueAsString(buildPayload(history, false)), StandardCharsets.UTF_8))
            .build();

        HttpResponse<String> resp = http.send(request, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        if (resp.statusCode() >= 400) {
            // 不回显上游原文（可能含敏感信息），只记日志
            log.warn("DeepSeek 返回 {}：{}", resp.statusCode(),
                resp.body() == null ? "" : resp.body().substring(0, Math.min(300, resp.body().length())));
            throw new IllegalStateException("上游 " + resp.statusCode());
        }

        JsonNode root = mapper.readTree(resp.body());
        JsonNode choices = root.path("choices");
        if (!choices.isArray() || choices.isEmpty()) {
            throw new IllegalStateException("响应缺少 choices");
        }
        String content = choices.get(0).path("message").path("content").asString("");
        if (content == null || content.isBlank()) {
            throw new IllegalStateException("回复为空");
        }
        return content.trim();
    }

    /**
     * 流式对话（SSE）。
     *
     * <p><b>为什么由本网关重新组装事件</b>，而不是把 DeepSeek 的原始 SSE 字节透传：
     * 上游是 OpenAI 格式（每个 chunk 一坨 JSON，末尾还有 [DONE]），前端解析起来又长
     * 又容易漏分支；而且流结束时还要补发配额、失败还要能退还。由这里解析一遍，
     * 只向前端发两类事件 —— {@code {"delta":"..."}} 与 {@code {"done":true,...}} —— 前端逻辑最短。
     *
     * <p><b>为什么要手动写响应流而不是 SseEmitter</b>：与本项目 AnalysisProxy 同一个理由——
     * 手动 {@code write + flush} 对分帧完全可控，不会被缓冲层攒到响应结束才吐。
     * 项目已关掉 server.compression，这是"逐字到达"的前提。
     *
     * <p>失败路径：配额已占但模型没跑出来 → 退还，不让用户白扣。
     */
    @PostMapping("/chat/stream")
    public void chatStream(@RequestBody(required = false) ChatBody body,
                           HttpServletRequest req, HttpServletResponse resp) throws IOException {
        String user = me(req);
        resp.setCharacterEncoding(StandardCharsets.UTF_8.name());
        if (user == null) { writeJsonError(resp, HttpStatus.UNAUTHORIZED, "请先登录"); return; }
        ChatRepository r = repo();
        if (r == null) { writeJsonError(resp, HttpStatus.SERVICE_UNAVAILABLE, "智能体暂不可用"); return; }
        if (!props.configured()) {
            writeJsonError(resp, HttpStatus.SERVICE_UNAVAILABLE, "智能体未配置（缺少 DEEPSEEK_API_KEY）");
            return;
        }

        String text = body == null || body.message() == null ? "" : body.message().trim();
        if (text.isEmpty()) { writeJsonError(resp, HttpStatus.BAD_REQUEST, "消息不能为空"); return; }
        if (text.length() > 2000) { writeJsonError(resp, HttpStatus.BAD_REQUEST, "单条消息最多 2000 字"); return; }

        int limit = props.dailyLimit();
        LocalDate today = LocalDate.now();

        // 先占配额（原子）。失败还没开始写流，可以正常回 JSON 状态码。
        if (limit > 0 && !r.tryConsume(user, today, limit)) {
            int used = r.used(user, today);
            writeJsonError(resp, HttpStatus.TOO_MANY_REQUESTS,
                "今天的对话次数已用完（" + limit + " 次/天），明天再来吧。", used, limit);
            return;
        }

        r.append(user, "user", text);

        // ★ 从这里开始进入 SSE，状态码已定死 200 —— 后续任何错误都只能以事件形式告知。
        resp.setStatus(HttpStatus.OK.value());
        resp.setContentType("text/event-stream; charset=UTF-8");
        resp.setHeader("Cache-Control", "no-cache, no-transform");
        resp.setHeader("X-Accel-Buffering", "no"); // 挡 nginx 之类反代的缓冲
        OutputStream out = resp.getOutputStream();

        StringBuilder answer = new StringBuilder();
        boolean upstreamOk = false;
        try {
            HttpRequest request = HttpRequest.newBuilder(
                    URI.create(props.baseUrl() + "/chat/completions"))
                .header("Content-Type", "application/json")
                .header("Authorization", "Bearer " + props.apiKey())
                // 流式长回答可能远超普通超时，给足
                .timeout(Duration.ofSeconds(Math.max(props.timeoutSeconds(), 180L)))
                .POST(HttpRequest.BodyPublishers.ofString(
                    mapper.writeValueAsString(buildPayload(r.recent(user, 20), true)),
                    StandardCharsets.UTF_8))
                .build();

            HttpResponse<InputStream> respUp =
                http.send(request, HttpResponse.BodyHandlers.ofInputStream());

            if (respUp.statusCode() >= 400) {
                String errBody;
                try (InputStream in = respUp.body()) {
                    errBody = new String(in.readAllBytes(), StandardCharsets.UTF_8);
                }
                log.warn("DeepSeek 流式返回 {}：{}", respUp.statusCode(),
                    errBody.substring(0, Math.min(300, errBody.length())));
                throw new IllegalStateException("上游 " + respUp.statusCode());
            }

            upstreamOk = true;
            try (BufferedReader br = new BufferedReader(
                    new InputStreamReader(respUp.body(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = br.readLine()) != null) {
                    if (line.isEmpty() || line.startsWith(":")) continue;   // 空行 / 保活注释
                    if (!line.startsWith("data:")) continue;
                    String data = line.substring(5).trim();
                    if (data.equals("[DONE]")) break;
                    String delta = extractDelta(data);
                    if (delta == null || delta.isEmpty()) continue;
                    answer.append(delta);
                    writeEvent(out, Map.of("delta", delta));
                }
            }

            if (answer.length() == 0) throw new IllegalStateException("上游没有返回任何内容");

            // 落库 + 回传最新配额
            r.append(user, "assistant", answer.toString());
            int newUsed = limit > 0 ? r.used(user, today) : 0;
            Map<String, Object> done = new LinkedHashMap<>();
            done.put("done", true);
            done.put("used", newUsed);
            done.put("dailyLimit", limit);
            done.put("remaining", limit <= 0 ? null : Math.max(0, limit - newUsed));
            writeEvent(out, done);
        } catch (Exception e) {
            log.warn("智能体流式失败：{}", e.toString());
            // ★ 只有在"一个字都没吐出来"时才退还配额：已经答了一半的，用户毕竟看到了内容，
            //   按一次计才合理（也避免"答完就断线"变成免费额度）。
            if (answer.length() == 0) {
                if (limit > 0) r.release(user, today);
                try {
                    writeEvent(out, Map.of("error", "UPSTREAM", "message", "智能体暂时无法回答，请稍后再试"));
                } catch (IOException ignored) { /* 客户端可能已断开 */ }
            }
        } finally {
            try { out.flush(); } catch (IOException ignored) { }
        }
    }

    /** 从 DeepSeek 的一个 chunk 里取 choices[0].delta.content；取不到返回 null。 */
    private String extractDelta(String json) {
        try {
            JsonNode root = mapper.readTree(json);
            JsonNode choices = root.path("choices");
            if (!choices.isArray() || choices.isEmpty()) return null;
            JsonNode content = choices.get(0).path("delta").path("content");
            return content.isMissingNode() || content.isNull() ? null : content.asString("");
        } catch (Exception e) {
            return null; // 单个坏块不值得中断整条流
        }
    }

    /** 写一帧 SSE：{@code data: <json>\n\n} 并立刻 flush（不 flush 前端就收不到"逐字"）。 */
    private void writeEvent(OutputStream out, Object payload) throws IOException {
        String json = mapper.writeValueAsString(payload);
        out.write(("data: " + json + "\n\n").getBytes(StandardCharsets.UTF_8));
        out.flush();
    }

    /** 流还没开始前，用普通 JSON 报错（带正确的状态码）。 */
    private void writeJsonError(HttpServletResponse resp, HttpStatus status, String message) throws IOException {
        writeJsonError(resp, status, message, null, null);
    }

    private void writeJsonError(HttpServletResponse resp, HttpStatus status, String message,
                                Integer used, Integer limit) throws IOException {
        resp.setStatus(status.value());
        resp.setContentType("application/json; charset=UTF-8");
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("error", status.name());
        body.put("message", message);
        if (used != null) body.put("used", used);
        if (limit != null) body.put("dailyLimit", limit);
        resp.getOutputStream().write(mapper.writeValueAsBytes(body));
        resp.getOutputStream().flush();
    }

    private ResponseEntity<?> error(HttpStatus status, String message) {
        return ResponseEntity.status(status)
            .body(Map.of("error", status.name(), "message", message));
    }
}
