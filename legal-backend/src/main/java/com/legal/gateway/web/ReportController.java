package com.legal.gateway.web;

import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import com.legal.gateway.auth.AuthProperties;
import com.legal.gateway.auth.DbAuthService;
import com.legal.gateway.auth.PassphraseAuthFilter;
import com.legal.gateway.config.LegalProperties;
import com.legal.gateway.db.ReportRepository;
import com.legal.gateway.db.UserRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import jakarta.servlet.http.HttpServletRequest;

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
 * 历史报告。方案 B：正文 + 归属 + 元数据从 {@code reports} 表读写（单一真相），
 * 归属靠 owner 列做数据库级按人隔离 —— 不再依赖 audit.jsonl 的 user 字段。
 *
 * <p>新报告由 Python 落盘后，网关在读取时调 {@code syncFromFiles} 增量入库，
 * 不侵入 SSE 透传链路。数据库不可用时回退到文件读取（兼容旧部署）。
 */
@RestController
@RequestMapping("/api/v1/reports")
public class ReportController {

    private static final Logger log = LoggerFactory.getLogger(ReportController.class);
    private static final Pattern NAME_RE = Pattern.compile("^\\d{8}-\\d{6}\\.md$");

    private final LegalProperties props;
    private final AuthProperties auth;
    private final ObjectMapper mapper;
    private final ReportMetaStore metaStore;
    private final ObjectProvider<DbAuthService> dbAuth;
    private final ObjectProvider<ReportRepository> repoProvider;

    @org.springframework.beans.factory.annotation.Autowired
    public ReportController(LegalProperties props, AuthProperties auth, ObjectMapper mapper,
                            ReportMetaStore metaStore, ObjectProvider<DbAuthService> dbAuth,
                            ObjectProvider<ReportRepository> repoProvider) {
        this.props = props;
        this.auth = auth;
        this.mapper = mapper;
        this.metaStore = metaStore;
        this.dbAuth = dbAuth;
        this.repoProvider = repoProvider;
    }

    /** 兼容旧测试构造（无 repository）。 */
    public ReportController(LegalProperties props, AuthProperties auth, ObjectMapper mapper,
                            ReportMetaStore metaStore, ObjectProvider<DbAuthService> dbAuth) {
        this(props, auth, mapper, metaStore, dbAuth, null);
    }

    /** 数据库模式是否可用（表存在才走库）。 */
    private ReportRepository dbRepo() {
        if (repoProvider == null) return null;
        ReportRepository r = repoProvider.getIfAvailable();
        return r != null && r.tableReady() ? r : null;
    }

    // ------------------------------------------------------------------
    // 列表
    // ------------------------------------------------------------------
    @GetMapping
    public ResponseEntity<Map<String, Object>> list(
            @RequestParam(defaultValue = "50") int limit,
            @RequestParam(defaultValue = "0") int offset,
            @RequestParam(defaultValue = "") String q,
            HttpServletRequest request) {
        String me = PassphraseAuthFilter.currentUser(request);
        ReportRepository repo = dbRepo();

        if (repo != null) {
            // 增量同步新报告（Python 落盘后网关在这里纳入数据库）
            repo.syncFromFiles(props.auditFilePath(), props.outDirPath(), "admin");
            boolean admin = isAdminUser(me);
            // ★ 按人隔离就在这一列：admin 传 null 看全部，普通用户只能看自己的
            List<ReportRepository.ReportRow> rows = repo.list(admin ? null : me, limit, offset, q);
            List<Map<String, Object>> items = new ArrayList<>();
            for (ReportRepository.ReportRow r : rows) items.add(fromRow(r));
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("total", repo.list(admin ? null : me, 200, 0, q).size());
            out.put("offset", Math.max(0, offset));
            out.put("limit", Math.max(1, Math.min(limit, 200)));
            out.put("items", items);
            return ResponseEntity.ok(out);
        }

        // ---- 回退：数据库不可用，读文件（兼容旧部署）----
        List<JsonNode> recs = new ArrayList<>();
        for (JsonNode r : auditRecords()) {
            if (!r.path("report").isTextual()) continue;
            String name = r.get("report").asText();
            if (!reportExists(name) || metaStore.isDeleted(name)) continue;
            if (!isAdminUser(me) && !visibleWithOwner(r, name, me)) continue;
            recs.add(r);
        }
        if (!q.isBlank()) {
            String needle = q.trim().toLowerCase();
            recs.removeIf(r -> !r.path("query").asText("").toLowerCase().contains(needle));
        }
        int lim = Math.max(1, Math.min(limit, 200));
        int off = Math.max(0, offset);
        List<Map<String, Object>> items = new ArrayList<>();
        for (int i = off; i < Math.min(recs.size(), off + lim); i++) {
            JsonNode rec = recs.get(i);
            Map<String, Object> item = summary(rec);
            overlayMeta(item, text(rec, "report"), rec, me);
            items.add(item);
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
    public ResponseEntity<Map<String, Object>> detail(@PathVariable String name,
                                                      HttpServletRequest request) {
        String me = PassphraseAuthFilter.currentUser(request);
        ReportRepository repo = dbRepo();
        if (repo != null) {
            var row = repo.findByName(name);
            if (row.isEmpty() || row.get().deleted()) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            // 按人隔离：非管理员只能看自己的
            if (!isAdminUser(me) && !me.equals(row.get().owner())) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("name", name);
            out.put("markdown", row.get().markdown());
            out.put("meta", fromRow(row.get()));
            return ResponseEntity.ok(out);
        }

        // ---- 回退文件 ----
        Path p = resolveReport(name);
        if (p == null) return badRequest("报告名不合法：只接受 out/ 下的 时间戳.md");
        if (metaStore.isDeleted(name) || !Files.isRegularFile(p)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        String md;
        try {
            md = Files.readString(p, StandardCharsets.UTF_8);
        } catch (IOException e) {
            log.error("读报告失败 {}", p, e);
            return ResponseEntity.status(500).body(Map.of("message", "报告暂时读不出来"));
        }
        JsonNode meta = findAudit(name);
        if (meta != null && !isAdminUser(me) && !visibleWithOwner(meta, name, me)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("name", name);
        out.put("markdown", md);
        Map<String, Object> m = meta == null ? new LinkedHashMap<>() : summary(meta);
        overlayMeta(m, name, meta, me);
        out.put("meta", m);
        return ResponseEntity.ok(out);
    }

    // ------------------------------------------------------------------
    // 元数据增删改 + 软删除 / 恢复
    // ------------------------------------------------------------------
    @PatchMapping("/{name}/meta")
    public ResponseEntity<Map<String, Object>> patchMeta(
            @PathVariable String name,
            @RequestBody(required = false) JsonNode body,
            HttpServletRequest request) {
        String me = PassphraseAuthFilter.currentUser(request);
        ReportRepository repo = dbRepo();
        if (repo != null) {
            var row = repo.findByName(name);
            if (row.isEmpty() || row.get().deleted()) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            if (!canWriteDb(row.get(), me)) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            String title = null, note = null, tags = null;
            Boolean starred = null;
            if (body != null && body.isObject()) {
                if (body.has("title")) title = trimmed(body.get("title"));
                if (body.has("note")) note = trimmed(body.get("note"));
                if (body.has("tags")) tags = tagsJson(body.get("tags"));
                if (body.has("starred")) starred = body.get("starred").asBoolean(false);
            }
            repo.updateMeta(name, title, note, tags, starred, me);
            return ResponseEntity.ok(fromRow(repo.findByName(name).orElse(row.get())));
        }

        // ---- 回退文件 ----
        Path p = resolveReport(name);
        if (p == null || metaStore.isDeleted(name) || !Files.isRegularFile(p)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        if (!canWrite(findAudit(name), name, me)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        ReportMetaStore.Meta updated = metaStore.update(name, body, me);
        return ResponseEntity.ok(metaView(updated, findAudit(name), me));
    }

    @DeleteMapping("/{name}")
    public ResponseEntity<Map<String, Object>> delete(@PathVariable String name, HttpServletRequest request) {
        String me = PassphraseAuthFilter.currentUser(request);
        ReportRepository repo = dbRepo();
        if (repo != null) {
            var row = repo.findByName(name);
            if (row.isEmpty() || row.get().deleted()) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            if (!canWriteDb(row.get(), me)) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            repo.setDeleted(name, true, me);
            return ResponseEntity.ok(Map.of("name", name, "deleted", true));
        }
        Path p = resolveReport(name);
        if (p == null || metaStore.isDeleted(name) || !Files.isRegularFile(p)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        if (!canWrite(findAudit(name), name, me)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        metaStore.setDeleted(name, true, me);
        return ResponseEntity.ok(Map.of("name", name, "deleted", true));
    }

    @PostMapping("/{name}/restore")
    public ResponseEntity<Map<String, Object>> restore(@PathVariable String name, HttpServletRequest request) {
        String me = PassphraseAuthFilter.currentUser(request);
        ReportRepository repo = dbRepo();
        if (repo != null) {
            var row = repo.findByName(name);
            if (row.isEmpty()) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            if (!canWriteDb(row.get(), me)) {
                return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
            }
            repo.setDeleted(name, false, me);
            return ResponseEntity.ok(Map.of("name", name, "deleted", false));
        }
        Path p = resolveReport(name);
        if (p == null || !Files.isRegularFile(p)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        if (!canWrite(findAudit(name), name, me)) {
            return ResponseEntity.status(404).body(Map.of("message", "报告不存在：" + name));
        }
        metaStore.setDeleted(name, false, me);
        return ResponseEntity.ok(Map.of("name", name, "deleted", false));
    }

    // ------------------------------------------------------------------
    // 内部
    // ------------------------------------------------------------------

    /** 数据库行的写权限：管理员全部；否则只能改自己的。 */
    private boolean canWriteDb(ReportRepository.ReportRow row, String me) {
        if (!auth.enabled()) return true;
        if (me == null) return false;
        if (isAdminUser(me)) return true;
        return me.equals(row.owner());
    }

    /** 基础可见判据（测试直接接触，保留旧语义）。 */
    boolean visible(JsonNode rec, String me) {
        if (!auth.enabled()) return true;
        if (me == null) return false;
        if (isAdminUser(me)) return true;
        JsonNode u = rec.get("user");
        if (u == null || !u.isTextual() || u.asText().isBlank()) return auth.shareLegacyReports();
        return me.equals(u.asText());
    }

    private boolean visibleWithOwner(JsonNode rec, String name, String me) {
        String override = metaStore.ownerOf(name);
        if (override != null) {
            if (me == null) return false;
            if (isAdminUser(me)) return true;
            return me.equals(override);
        }
        return visible(rec, me);
    }

    boolean canWrite(JsonNode rec, String name, String me) {
        if (!auth.enabled()) return true;
        if (me == null) return false;
        if (isAdminUser(me)) return true;
        String owner = metaStore.ownerOf(name);
        if (owner != null) return me.equals(owner);
        if (rec == null) return false;
        JsonNode u = rec.get("user");
        if (u == null || !u.isTextual() || u.asText().isBlank()) return false;
        return me.equals(u.asText());
    }

    private boolean isAdminUser(String me) {
        if (me == null || me.isBlank()) return false;
        if (auth.isAdmin(me)) return true;
        DbAuthService db = dbAuth.getIfAvailable();
        return db != null && db.available()
            && db.findUser(me).map(UserRecord::isAdmin).orElse(false);
    }

    /** 数据库行 → 前端 ReportSummary/详情 meta 结构。 */
    private Map<String, Object> fromRow(ReportRepository.ReportRow r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("name", r.name());
        m.put("ts", r.ts());
        m.put("query", r.query());
        m.put("mode", r.mode());
        m.put("model", r.model());
        m.put("confidence", r.confidence());
        m.put("passed", r.passed());
        m.put("charge", r.charge());
        m.put("elapsed_s", r.elapsedS());
        m.put("n_violations", r.nViolations());
        m.put("owner", r.owner());
        m.put("title", r.title() == null ? "" : r.title());
        m.put("note", r.note() == null ? "" : r.note());
        m.put("tags", parseTags(r.tags()));
        m.put("starred", r.starred());
        m.put("deleted", r.deleted());
        m.put("updated_ts", r.updatedAt());
        m.put("updated_by", r.updatedBy());
        m.put("editable", true);
        return m;
    }

    private List<String> parseTags(String json) {
        if (json == null || json.isBlank()) return List.of();
        try {
            JsonNode n = mapper.readTree(json);
            List<String> out = new ArrayList<>();
            if (n.isArray()) for (JsonNode t : n) if (t.isTextual()) out.add(t.asText());
            return out;
        } catch (Exception e) {
            return List.of();
        }
    }

    private String tagsJson(JsonNode v) {
        var arr = mapper.createArrayNode();
        if (v != null && v.isArray()) {
            for (JsonNode t : v) if (t.isTextual()) arr.add(t.asText().trim());
        }
        try { return mapper.writeValueAsString(arr); } catch (Exception e) { return "[]"; }
    }

    private static String trimmed(JsonNode v) {
        String s = v != null && v.isTextual() ? v.asText().trim() : "";
        return s.length() > 2000 ? s.substring(0, 2000) : s;
    }

    private JsonNode findAudit(String name) {
        for (JsonNode r : auditRecords()) {
            if (name.equals(r.path("report").asText())) return r;
        }
        return null;
    }

    private void overlayMeta(Map<String, Object> m, String name, JsonNode rec, String me) {
        ReportMetaStore.Meta meta = metaStore.view(name);
        m.put("title", meta.title());
        m.put("note", meta.note());
        m.put("tags", meta.tags());
        m.put("starred", meta.starred());
        m.put("owner", meta.owner());
        m.put("updated_ts", meta.updatedTs());
        m.put("updated_by", meta.updatedBy());
        m.put("editable", canWrite(rec, name, me));
    }

    private Map<String, Object> metaView(ReportMetaStore.Meta meta, JsonNode rec, String me) {
        Map<String, Object> m = rec == null ? new LinkedHashMap<>() : summary(rec);
        m.put("title", meta.title());
        m.put("note", meta.note());
        m.put("tags", meta.tags());
        m.put("starred", meta.starred());
        m.put("owner", meta.owner());
        m.put("updated_ts", meta.updatedTs());
        m.put("updated_by", meta.updatedBy());
        m.put("editable", true);
        return m;
    }

    Path resolveReport(String name) {
        if (name == null || !NAME_RE.matcher(name).matches()) return null;
        Path root = props.outDirPath();
        Path p = root.resolve(name).normalize();
        if (!root.equals(p.getParent())) return null;
        return p;
    }

    private boolean reportExists(String name) {
        Path p = resolveReport(name);
        return p != null && Files.isRegularFile(p);
    }

    private List<JsonNode> auditRecords() {
        Path f = props.auditFilePath();
        if (!Files.isRegularFile(f)) {
            log.warn("审计文件不存在：{}", f.toAbsolutePath());
            return List.of();
        }
        List<JsonNode> out = new ArrayList<>();
        try {
            for (String line : Files.readAllLines(f, StandardCharsets.UTF_8)) {
                if (line.isBlank()) continue;
                try { out.add(mapper.readTree(line)); }
                catch (JacksonException bad) { /* 坏行跳过 */ }
            }
        } catch (IOException e) {
            log.error("读审计失败 {}", f.toAbsolutePath(), e);
            return List.of();
        }
        Collections.reverse(out);
        return out;
    }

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
        m.put("n_violations", r.path("violations").isArray() ? r.get("violations").size() : 0);
        return m;
    }

    private static String text(JsonNode r, String field) {
        JsonNode v = r.get(field);
        return v == null || v.isNull() ? null : v.asText();
    }

    private ResponseEntity<Map<String, Object>> badRequest(String msg) {
        return ResponseEntity.status(400).body(Map.of("message", msg));
    }
}
