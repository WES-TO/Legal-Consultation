package com.legal.gateway.web;

import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import com.legal.gateway.config.LegalProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * 历史报告。**网关直接读文件，不转发给 Python。**
 *
 * <p>为什么不转发：历史记录是只读的文件读取（{@code out/*.md} + {@code logs/audit.jsonl}），
 * 完全不依赖分析内核。放在网关侧意味着 <b>Python 挂了这个页面照样能用</b> ——
 * 系统状态出问题时，用户往往正是要回去翻历史。
 *
 * <p>响应结构与 Python 侧的同名接口（{@code Legal Consultation/api.py}）**保持一致**，
 * 前端换后端时一个字段都不用改。
 */
@RestController
@RequestMapping("/api/v1/reports")
public class ReportController {

    private static final Logger log = LoggerFactory.getLogger(ReportController.class);

    /**
     * ★ 报告文件名的允许形状：{@code YYYYMMDD-HHMMSS.md}。
     *
     * <p>文件名来自 URL，**必须当成不可信输入**。这个正则挡住 {@code ../}、
     * {@code %2f} 编码绕过、以及子目录穿透。
     */
    private static final Pattern NAME_RE = Pattern.compile("^\\d{8}-\\d{6}\\.md$");

    private final LegalProperties props;
    private final ObjectMapper mapper;

    public ReportController(LegalProperties props, ObjectMapper mapper) {
        this.props = props;
        this.mapper = mapper;
    }

    // ------------------------------------------------------------------
    // 列表
    // ------------------------------------------------------------------
    @GetMapping
    public ResponseEntity<Map<String, Object>> list(
            @RequestParam(defaultValue = "50") int limit,
            @RequestParam(defaultValue = "0") int offset,
            @RequestParam(defaultValue = "") String q) {

        List<JsonNode> recs = new ArrayList<>();
        for (JsonNode r : auditRecords()) {
            // 审计里有记录、但 .md 被删掉了是可能的（手工清理、磁盘清理）。
            // 列表必须校验文件真的还在，否则前端点进去就是 404。
            if (r.path("report").isTextual() && reportExists(r.get("report").asText())) {
                recs.add(r);
            }
        }

        // 审计是 append-only 的，最新的在最后一行 —— auditRecords() 已倒序
        if (!q.isBlank()) {
            String needle = q.trim().toLowerCase();
            recs.removeIf(r -> !r.path("query").asText("").toLowerCase().contains(needle));
        }

        int lim = Math.max(1, Math.min(limit, 200));
        int off = Math.max(0, offset);
        List<Map<String, Object>> items = new ArrayList<>();
        for (int i = off; i < Math.min(recs.size(), off + lim); i++) {
            items.add(summary(recs.get(i)));
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("total", recs.size());
        out.put("offset", off);
        out.put("limit", lim);
        out.put("items", items);
        return ResponseEntity.ok(out);
    }

    // ------------------------------------------------------------------
    // 详情
    // ------------------------------------------------------------------
    @GetMapping("/{name}")
    public ResponseEntity<Map<String, Object>> detail(@PathVariable String name) {
        Path p = resolveReport(name);
        if (p == null) {
            // 不区分"格式不对"和"越界了" —— 那等于给探测者递情报
            return badRequest("报告名不合法：只接受 out/ 下的 时间戳.md");
        }
        if (!Files.isRegularFile(p)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        String md;
        try {
            md = Files.readString(p, StandardCharsets.UTF_8);
        } catch (IOException e) {
            log.error("读报告失败 {}", p, e);
            return ResponseEntity.status(500).body(Map.of("message", "报告读不出来：" + e.getMessage()));
        }

        JsonNode meta = null;
        for (JsonNode r : auditRecords()) {
            if (name.equals(r.path("report").asText())) {
                meta = r;
                break;
            }
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("name", name);
        out.put("markdown", md);
        out.put("meta", meta == null ? summaryOrNull(null) : summary(meta));
        return ResponseEntity.ok(out);
    }

    // ------------------------------------------------------------------
    // 内部
    // ------------------------------------------------------------------

    /**
     * 把 URL 里的文件名解析成 {@code out-dir} 下的真实路径。**过不了返回 null。**
     *
     * <p>两道防线缺一不可（与 Python 侧 {@code api.py::_report_path} 同一套做法）：
     * <ol>
     *   <li>正则卡死文件名形状 —— 挡住 {@code ../} 和编码绕过；</li>
     *   <li>{@code normalize()} 之后校验父目录就是 out-dir —— 正则挡不住符号链接，
     *       这一步才是最终的边界。用 {@code normalize()} 而非 {@code toRealPath()}，
     *       因为后者要求文件必须存在，会把"文件不存在"和"路径越界"混成同一个错误。</li>
     * </ol>
     */
    Path resolveReport(String name) {
        if (name == null || !NAME_RE.matcher(name).matches()) {
            return null;
        }
        Path root = props.outDirPath();
        Path p = root.resolve(name).normalize();
        if (!root.equals(p.getParent())) {
            return null;
        }
        return p;
    }

    private boolean reportExists(String name) {
        Path p = resolveReport(name);
        return p != null && Files.isRegularFile(p);
    }

    /** 读审计并**倒序**（append-only，最新在最后一行）。坏行跳过，不让整个列表挂掉。 */
    private List<JsonNode> auditRecords() {
        Path f = props.auditFilePath();
        if (!Files.isRegularFile(f)) {
            log.warn("审计文件不存在：{}", f.toAbsolutePath());
            return List.of();
        }
        List<JsonNode> out = new ArrayList<>();
        try {
            for (String line : Files.readAllLines(f, StandardCharsets.UTF_8)) {
                if (line.isBlank()) {
                    continue;
                }
                try {
                    out.add(mapper.readTree(line));
                } catch (JacksonException bad) {
                    // 写了一半的坏行 —— 跳过，不让整个列表挂掉
                }
            }
        } catch (IOException e) {
            log.error("读审计失败 {}", f.toAbsolutePath(), e);
            return List.of();
        }
        Collections.reverse(out);
        return out;
    }

    /** 审计记录 → 列表项。字段名与前端 types.ts 的 ReportSummary 一一对应 */
    private Map<String, Object> summary(JsonNode r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("name", text(r, "report"));
        m.put("ts", text(r, "ts"));
        m.put("query", text(r, "query"));
        m.put("mode", text(r, "mode"));
        m.put("model", text(r, "model"));
        m.put("confidence", text(r, "confidence"));
        m.put("passed", r.hasNonNull("passed") ? r.get("passed").asBoolean() : null);
        m.put("charge", text(r, "charge"));
        m.put("elapsed_s", r.hasNonNull("elapsed_s") ? r.get("elapsed_s").asDouble() : null);
        // 列表只需要知道"有没有被拦"，明细留给详情页
        m.put("n_violations", r.path("violations").isArray() ? r.get("violations").size() : 0);
        return m;
    }

    private Map<String, Object> summaryOrNull(JsonNode r) {
        return r == null ? null : summary(r);
    }

    private static String text(JsonNode r, String field) {
        JsonNode v = r.get(field);
        return v == null || v.isNull() ? null : v.asText();
    }

    private ResponseEntity<Map<String, Object>> badRequest(String msg) {
        return ResponseEntity.status(400).body(Map.of("message", msg));
    }
}
