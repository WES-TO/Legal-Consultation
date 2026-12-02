package com.legal.gateway.admin;

import com.legal.gateway.auth.AuthProperties;
import com.legal.gateway.auth.DbAuthService;
import com.legal.gateway.auth.PassphraseAuthFilter;
import com.legal.gateway.config.LegalProperties;
import com.legal.gateway.db.UserRecord;
import com.legal.gateway.proxy.AnalysisProxy;
import com.legal.gateway.web.ReportMetaStore;
import jakarta.servlet.http.HttpServletRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;

/**
 * 管理端 API（/api/v1/admin/**），所有端点要求管理员。
 * 七个板块：全局统计 / 用户管理 / 报告治理 / 审计日志 / 额度模型 / 服务健康 / 法条库治理。
 */
@RestController
@RequestMapping("/api/v1/admin")
public class AdminController {

    private static final Logger log = LoggerFactory.getLogger(AdminController.class);
    private static final java.util.regex.Pattern USERNAME_RE =
        java.util.regex.Pattern.compile("^[A-Za-z0-9_.-]{2,64}$");

    /** 最高管理员 admin：其他人不能改；本人可改密/显示名，但不能降级/禁用/删除。 */
    private static final String SUPER_ADMIN = "admin";
    /** 评委账号：完全只读，任何人都不能改（含改密/改角色/禁用/删除/改显示名），连自己也不行。 */
    private static final java.util.Set<String> JUDGE_ACCOUNTS =
        java.util.Set.of("judge_user", "judge_admin");

    private final ObjectProvider<DbAuthService> dbAuth;
    private final AuthProperties auth;
    private final LegalProperties props;
    private final ObjectMapper mapper;
    private final AnalysisProxy proxy;
    private final ReportMetaStore metaStore;
    private final ObjectProvider<com.legal.gateway.db.ReportRepository> reports;
    private final ObjectProvider<com.legal.gateway.db.UserFeatureRepository> features;
    private final ObjectProvider<com.legal.gateway.db.ChatRepository> chats;

    public AdminController(ObjectProvider<DbAuthService> dbAuth, AuthProperties auth,
                           LegalProperties props, ObjectMapper mapper,
                           AnalysisProxy proxy, ReportMetaStore metaStore,
                           ObjectProvider<com.legal.gateway.db.ReportRepository> reports,
                           ObjectProvider<com.legal.gateway.db.UserFeatureRepository> features,
                           ObjectProvider<com.legal.gateway.db.ChatRepository> chats) {
        this.dbAuth = dbAuth;
        this.auth = auth;
        this.props = props;
        this.mapper = mapper;
        this.proxy = proxy;
        this.metaStore = metaStore;
        this.reports = reports;
        this.features = features;
        this.chats = chats;
    }

    /** 法宝相关仓库（表未就绪则 null）。 */
    private com.legal.gateway.db.ChatRepository chatRepo() {
        if (chats == null) return null;
        var r = chats.getIfAvailable();
        return r != null && r.tableReady() ? r : null;
    }

    private com.legal.gateway.db.ReportRepository reportRepo() {
        if (reports == null) return null;
        var r = reports.getIfAvailable();
        return r != null && r.tableReady() ? r : null;
    }

    // ========== 一、全局统计 ==========
    @GetMapping("/stats")
    public ResponseEntity<?> stats(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());

        // ★ 数据库模式：从 reports 表聚合（单一真相）
        var repo = reportRepo();
        if (repo != null) {
            repo.syncFromFiles(props.auditFilePath(), props.outDirPath(), "admin");
            Map<String, Integer> byMode = new LinkedHashMap<>();
            Map<String, Integer> byOwner = new LinkedHashMap<>();
            Map<String, Integer> byDay = new LinkedHashMap<>();
            for (Map<String, Object> row : repo.aggregate("mode")) {
                byMode.put(String.valueOf(row.get("k")), ((Number) row.get("n")).intValue());
            }
            for (Map<String, Object> row : repo.aggregate("owner")) {
                byOwner.put(String.valueOf(row.get("k")), ((Number) row.get("n")).intValue());
            }
            for (Map<String, Object> row : repo.aggregate("day")) {
                byDay.put(String.valueOf(row.get("k")), ((Number) row.get("n")).intValue());
            }
            DbAuthService db = dbAuth.getIfAvailable();
            var allUsers = db == null ? java.util.List.<UserRecord>of() : db.listUsers();
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("totalReports", repo.countAll());
            out.put("gatePassed", repo.countPassed());
            out.put("gateBlocked", repo.countAll() - repo.countPassed());
            out.put("totalViolations", repo.countViolations());
            out.put("byMode", byMode);
            out.put("byOwner", byOwner);
            out.put("byDay", byDay);
            out.put("totalUsers", allUsers.size());
            out.put("enabledUsers", (int) allUsers.stream().filter(UserRecord::enabled).count());
            return ResponseEntity.ok(out);
        }

        // ---- 回退：读审计文件 ----
        List<JsonNode> audit = auditRecords();
        Map<String, Integer> byMode = new LinkedHashMap<>();
        Map<String, Integer> byOwner = new LinkedHashMap<>();
        Map<String, Integer> byDay = new LinkedHashMap<>();
        int passed = 0, blocked = 0, violations = 0;
        for (JsonNode r : audit) {
            String mode = r.path("mode").asText("unknown");
            if (mode.isBlank()) mode = "unknown";
            byMode.merge(mode, 1, Integer::sum);
            String owner = r.path("user").asText("");
            if (owner.isBlank()) owner = "（无归属）";
            byOwner.merge(owner, 1, Integer::sum);
            String ts = r.path("ts").asText("");
            if (ts.length() >= 10) byDay.merge(ts.substring(0, 10), 1, Integer::sum);
            if (r.has("passed")) {
                if (r.get("passed").asBoolean(false)) passed++; else blocked++;
            }
            if (r.path("violations").isArray()) violations += r.get("violations").size();
        }
        DbAuthService db = dbAuth.getIfAvailable();
        int enabledUsers = 0, totalUsers = 0;
        if (db != null) {
            var all = db.listUsers();
            totalUsers = all.size();
            enabledUsers = (int) all.stream().filter(UserRecord::enabled).count();
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("totalReports", audit.size());
        out.put("gatePassed", passed);
        out.put("gateBlocked", blocked);
        out.put("totalViolations", violations);
        out.put("byMode", byMode);
        out.put("byOwner", byOwner);
        out.put("byDay", byDay);
        out.put("totalUsers", totalUsers);
        out.put("enabledUsers", enabledUsers);
        return ResponseEntity.ok(out);
    }

    // ========== 二、用户管理 ==========
    @GetMapping("/users")
    public ResponseEntity<?> listUsers(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        DbAuthService db = dbAuth.getIfAvailable();
        if (db == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "数据库未配置");
        List<Map<String, Object>> items = new ArrayList<>();
        for (UserRecord u : db.listUsers()) items.add(u.publicView());
        return ResponseEntity.ok(Map.of("items", items, "total", items.size()));
    }

    public record CreateUser(String username, String password, String role, String displayName) {}

    @PostMapping("/users")
    public ResponseEntity<?> createUser(@RequestBody(required = false) CreateUser body, HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        DbAuthService db = dbAuth.getIfAvailable();
        if (db == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "数据库未配置");
        if (body == null || body.username() == null || body.password() == null) {
            return error(HttpStatus.BAD_REQUEST, "用户名和密码不能为空");
        }
        String username = body.username().trim();
        if (!USERNAME_RE.matcher(username).matches()) {
            return error(HttpStatus.BAD_REQUEST, "用户名只能用字母、数字、_ . -，长度 2~64");
        }
        if (body.password().length() < 8) return error(HttpStatus.BAD_REQUEST, "密码至少 8 位");
        String role = "admin".equalsIgnoreCase(body.role()) ? "admin" : "user";
        try {
            db.users().insert(username, db.encodePassword(body.password()), role, body.displayName());
        } catch (org.springframework.dao.DuplicateKeyException e) {
            return error(HttpStatus.CONFLICT, "用户名已存在：" + username);
        }
        log.info("管理员 {} 新建用户 {}（{}）", me(req), username, role);
        return ResponseEntity.ok(Map.of("username", username, "role", role));
    }

    @PatchMapping("/users/{username}")
    public ResponseEntity<?> updateUser(@PathVariable String username,
                                        @RequestBody(required = false) JsonNode body,
                                        HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        DbAuthService db = dbAuth.getIfAvailable();
        if (db == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "数据库未配置");
        var target = db.findUser(username);
        if (target.isEmpty()) return error(HttpStatus.NOT_FOUND, "用户不存在：" + username);
        if (body == null || !body.isObject()) return error(HttpStatus.BAD_REQUEST, "请求体必须是 JSON 对象");

        // ★ 评委账号完全只读：任何人（含本人）都不能改动
        if (JUDGE_ACCOUNTS.contains(username)) {
            return error(HttpStatus.FORBIDDEN, "评委账号受保护，不能修改（含改密/角色/状态）");
        }
        // ★ 最高管理员保护：除本人改密/改显示名外，其他管理员不得改动 admin
        if (SUPER_ADMIN.equals(username)) {
            if (!SUPER_ADMIN.equals(me(req))) {
                return error(HttpStatus.FORBIDDEN, "admin 是最高管理员，其他管理员无权修改");
            }
            if (body.has("role") || body.has("enabled")) {
                return error(HttpStatus.FORBIDDEN, "最高管理员不能被降级或禁用");
            }
        }

        if (body.has("password")) {
            JsonNode p = body.get("password");
            if (!p.isTextual() || p.asText().length() < 8) return error(HttpStatus.BAD_REQUEST, "密码至少 8 位");
            db.users().updatePasswordHash(username, db.encodePassword(p.asText()));
        }
        if (body.has("displayName")) {
            JsonNode d = body.get("displayName");
            db.users().updateDisplayName(username, d.isTextual() ? d.asText().trim() : "");
        }
        if (body.has("role")) {
            String newRole = "admin".equalsIgnoreCase(body.get("role").asText()) ? "admin" : "user";
            if (target.get().isAdmin() && !"admin".equals(newRole) && isLastAdmin(db, username)) {
                return error(HttpStatus.BAD_REQUEST, "不能降级最后一个启用的管理员");
            }
            db.users().updateRole(username, newRole);
        }
        if (body.has("enabled")) {
            boolean en = body.get("enabled").asBoolean(true);
            if (username.equals(me(req)) && !en) return error(HttpStatus.BAD_REQUEST, "不能禁用自己");
            if (target.get().isAdmin() && !en && isLastAdmin(db, username)) {
                return error(HttpStatus.BAD_REQUEST, "不能禁用最后一个启用的管理员");
            }
            db.users().updateEnabled(username, en);
        }
        log.info("管理员 {} 修改用户 {}", me(req), username);
        return ResponseEntity.ok(Map.of("username", username, "updated", true));
    }

    @DeleteMapping("/users/{username}")
    @Transactional
    public ResponseEntity<?> deleteUser(@PathVariable String username, HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        DbAuthService db = dbAuth.getIfAvailable();
        if (db == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "数据库未配置");
        if (username.equals(me(req))) return error(HttpStatus.BAD_REQUEST, "不能删除自己");
        if (JUDGE_ACCOUNTS.contains(username)) {
            return error(HttpStatus.FORBIDDEN, "评委账号受保护，不能删除");
        }
        if (SUPER_ADMIN.equals(username)) {
            return error(HttpStatus.FORBIDDEN, "最高管理员不能被删除");
        }
        var target = db.findUser(username);
        if (target.isEmpty()) return error(HttpStatus.NOT_FOUND, "用户不存在：" + username);
        if (target.get().isAdmin() && isLastAdmin(db, username)) {
            return error(HttpStatus.BAD_REQUEST, "不能删除最后一个启用的管理员");
        }
        // reports.owner 是外键且非空，不能先删用户。把报告转给最高管理员再删，
        // 避免管理员界面上点删除只得到一个 500。
        int moved = 0;
        var repo = reportRepo();
        if (repo != null) {
            moved = repo.reassignOwner(username, SUPER_ADMIN, me(req));
        }
        db.users().delete(username);
        log.info("管理员 {} 删除用户 {}，转移报告 {} 份", me(req), username, moved);
        return ResponseEntity.ok(Map.of(
            "username", username, "deleted", true, "reportsMoved", moved));
    }

    // ========== 三、报告治理 ==========
    @GetMapping("/reports")
    public ResponseEntity<?> reports(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var repo = reportRepo();
        if (repo != null) {
            repo.syncFromFiles(props.auditFilePath(), props.outDirPath(), "admin");
            List<Map<String, Object>> items = new ArrayList<>();
            for (var r : repo.listAll(500, 0)) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("name", r.name());
                m.put("ts", r.ts());
                m.put("query", r.query());
                m.put("mode", r.mode());
                m.put("passed", r.passed());
                m.put("owner", r.owner());
                m.put("title", r.title());
                m.put("deleted", r.deleted());
                items.add(m);
            }
            return ResponseEntity.ok(Map.of("items", items, "total", items.size()));
        }
        List<Map<String, Object>> items = new ArrayList<>();
        for (JsonNode r : auditRecords()) {
            if (!r.path("report").isTextual()) continue;
            String name = r.get("report").asText();
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("name", name);
            m.put("ts", r.path("ts").asText(""));
            m.put("query", r.path("query").asText(""));
            m.put("mode", r.path("mode").asText(""));
            m.put("passed", r.has("passed") ? r.get("passed").asBoolean(false) : null);
            ReportMetaStore.Meta meta = metaStore.view(name);
            m.put("owner", meta.owner() == null ? r.path("user").asText("") : meta.owner());
            m.put("title", meta.title());
            m.put("deleted", meta.deleted());
            items.add(m);
        }
        return ResponseEntity.ok(Map.of("items", items, "total", items.size()));
    }

    /** 改归属：写元数据 owner 字段，不动审计。 */
    @PatchMapping("/reports/{name}/owner")
    public ResponseEntity<?> setOwner(@PathVariable String name,
                                      @RequestBody JsonNode body, HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        String owner = body != null && body.has("owner") ? body.get("owner").asText("").trim() : "";
        var repo = reportRepo();
        if (repo != null && !owner.isBlank()) {
            repo.setOwner(name, owner, me(req));
        } else if (repo == null) {
            metaStore.update(name, mapper.createObjectNode().put("owner", owner), me(req));
        }
        return ResponseEntity.ok(Map.of("name", name, "owner", owner));
    }

    @DeleteMapping("/reports/{name}")
    public ResponseEntity<?> deleteReport(@PathVariable String name, HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var repo = reportRepo();
        if (repo != null) repo.setDeleted(name, true, me(req));
        else metaStore.setDeleted(name, true, me(req));
        return ResponseEntity.ok(Map.of("name", name, "deleted", true));
    }

    @PostMapping("/reports/{name}/restore")
    public ResponseEntity<?> restoreReport(@PathVariable String name, HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var repo = reportRepo();
        if (repo != null) repo.setDeleted(name, false, me(req));
        else metaStore.setDeleted(name, false, me(req));
        return ResponseEntity.ok(Map.of("name", name, "deleted", false));
    }

    // ========== 四、审计日志 ==========
    @GetMapping("/audit")
    public ResponseEntity<?> audit(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        List<Map<String, Object>> items = new ArrayList<>();
        var repo = reportRepo();
        if (repo != null) {
            for (var r : repo.listAll(500, 0)) {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("ts", r.ts());
                m.put("user", r.owner());
                m.put("action", "提交分析");
                m.put("query", r.query());
                m.put("passed", r.passed());
                m.put("elapsed_s", r.elapsedS());
                items.add(m);
            }
            return ResponseEntity.ok(Map.of("items", items, "total", items.size()));
        }
        for (JsonNode r : auditRecords()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("ts", r.path("ts").asText(""));
            m.put("user", r.path("user").asText("（无归属）"));
            m.put("action", "提交分析");
            m.put("query", r.path("query").asText(""));
            m.put("passed", r.has("passed") ? r.get("passed").asBoolean(false) : null);
            m.put("elapsed_s", r.has("elapsed_s") ? r.get("elapsed_s").asDouble() : null);
            items.add(m);
        }
        return ResponseEntity.ok(Map.of("items", items, "total", items.size()));
    }

    // ========== 收藏治理 ==========
    @GetMapping("/favorites")
    public ResponseEntity<?> adminFavorites(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var f = features == null ? null : features.getIfAvailable();
        if (f == null || !f.tableReady()) return error(HttpStatus.SERVICE_UNAVAILABLE, "收藏功能暂不可用");
        return ResponseEntity.ok(Map.of(
            "items", f.allFavorites(500), "total", f.countFavorites()));
    }

    // ========== 反馈治理 ==========
    @GetMapping("/feedback")
    public ResponseEntity<?> adminFeedback(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var f = features == null ? null : features.getIfAvailable();
        if (f == null || !f.tableReady()) return error(HttpStatus.SERVICE_UNAVAILABLE, "反馈功能暂不可用");
        return ResponseEntity.ok(Map.of(
            "items", f.allFeedback(500), "total", f.countFeedback()));
    }

    /** 管理端处理反馈：标记 status + 写回复。 */
    @PatchMapping("/feedback/{id}")
    public ResponseEntity<?> handleFeedback(@PathVariable long id,
                                            @RequestBody(required = false) JsonNode body,
                                            HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var f = features == null ? null : features.getIfAvailable();
        if (f == null || !f.tableReady()) return error(HttpStatus.SERVICE_UNAVAILABLE, "反馈功能暂不可用");
        String status = body != null && body.has("status") ? body.get("status").asText("open") : "open";
        if (!status.equals("open") && !status.equals("handled")) status = "open";
        String reply = body != null && body.has("reply") ? body.get("reply").asText("") : "";
        if (reply.length() > 1000) reply = reply.substring(0, 1000);
        f.updateFeedback(id, status, reply);
        return ResponseEntity.ok(Map.of("id", id, "status", status, "reply", reply));
    }

    // ========== 法宝治理 ==========

    /**
     * 查看用户与法宝的对话记录。{@code username} 为空 = 全部用户。
     * 同时返回各用户今日配额，方便一并展示。
     */
    @GetMapping("/agent/chats")
    public ResponseEntity<?> agentChats(HttpServletRequest req,
                                        @RequestParam(required = false) String username,
                                        @RequestParam(required = false) Integer limit) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var c = chatRepo();
        if (c == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "法宝功能暂不可用");
        java.time.LocalDate today = java.time.LocalDate.now();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("items", c.listAll(username, limit == null ? 200 : limit));
        out.put("total", c.countAll());
        out.put("quotaToday", c.todayByUser(today));
        out.put("filter", username == null ? "" : username);
        return ResponseEntity.ok(out);
    }

    /** 删除单条对话记录。 */
    @DeleteMapping("/agent/chats/{id}")
    public ResponseEntity<?> deleteAgentChat(@PathVariable long id, HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var c = chatRepo();
        if (c == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "法宝功能暂不可用");
        int n = c.deleteById(id);
        return ResponseEntity.ok(Map.of("id", id, "deleted", n > 0));
    }

    /** 清空指定用户的全部对话记录（不动该用户的配额）。 */
    @DeleteMapping("/agent/chats")
    public ResponseEntity<?> clearAgentChats(HttpServletRequest req,
                                             @RequestParam String username) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var c = chatRepo();
        if (c == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "法宝功能暂不可用");
        if (username == null || username.isBlank()) return error(HttpStatus.BAD_REQUEST, "缺少用户名");
        int n = c.deleteByUser(username.trim());
        return ResponseEntity.ok(Map.of("username", username.trim(), "deleted", n));
    }

    /** 重置某用户今天的配额（运维/演示用）。**不改历史记录**。 */
    @PostMapping("/agent/quota/{username}/reset")
    public ResponseEntity<?> resetAgentQuota(@PathVariable String username, HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        var c = chatRepo();
        if (c == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "法宝功能暂不可用");
        java.time.LocalDate today = java.time.LocalDate.now();
        c.resetQuota(username, today);
        return ResponseEntity.ok(Map.of("username", username, "used", c.quotaOf(username, today)));
    }

    // ========== 五、额度与模型 / 六、服务健康：转发 Python ==========
    @GetMapping("/models")
    public ResponseEntity<byte[]> models(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return ResponseEntity.status(HttpStatus.FORBIDDEN)
            .body(("{\"message\":\"" + denied.getBody() + "\"}").getBytes(StandardCharsets.UTF_8));
        try {
            return proxy.proxyGet("/api/v1/models");
        } catch (Exception e) {
            return ResponseEntity.status(503).body(("{\"error\":\"" + e.getMessage() + "\"}")
                .getBytes(StandardCharsets.UTF_8));
        }
    }

    @GetMapping("/health")
    public ResponseEntity<?> health(HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("gateway", Map.of("ok", true, "port", 8080));
        try {
            ResponseEntity<byte[]> r = proxy.proxyGet("/api/v1/health");
            out.put("analysis", mapper.readTree(r.getBody()));
        } catch (Exception e) {
            out.put("analysis", Map.of("ok", false, "error", e.getMessage()));
        }
        return ResponseEntity.ok(out);
    }

    // ========== 七、法条库治理 ==========
    @GetMapping("/norms")
    public ResponseEntity<?> norms(@RequestParam(defaultValue = "civil") String mode,
                                   @RequestParam(defaultValue = "") String q,
                                   HttpServletRequest req) {
        ResponseEntity<String> denied = requireAdmin(req);
        if (denied != null) return error(HttpStatus.FORBIDDEN, denied.getBody());
        // 文件名与 Legal Consultation/data/norms 实际命名一致：民事库叫 articles.jsonl。
        String file = switch (mode) {
            case "criminal" -> "criminal.jsonl";
            case "procedure" -> "procedure_criminal.jsonl";
            default -> "articles.jsonl";
        };
        Path f = props.normsDirPath().resolve(file);
        List<Map<String, Object>> items = new ArrayList<>();
        if (Files.isRegularFile(f)) {
            try (Stream<String> lines = Files.lines(f, StandardCharsets.UTF_8)) {
                lines.forEach(line -> {
                    // 法条 jsonl 带 # 开头的说明行，跳过
                    if (line.isBlank() || line.trim().startsWith("#")) return;
                    try {
                        JsonNode n = mapper.readTree(line);
                        String text = n.path("text").asText("");
                        if (!q.isBlank() && !text.contains(q) && !n.path("no").asText("").contains(q)) return;
                        Map<String, Object> m = new LinkedHashMap<>();
                        m.put("id", n.path("id").asText(""));
                        m.put("no", n.path("no").asText(""));
                        m.put("law", n.path("law").asText(""));
                        m.put("short", n.path("short").asText(""));
                        m.put("text", text);
                        m.put("tags", parseTagsValue(n.get("tags")));
                        m.put("status", n.path("status").asText(""));
                        m.put("effective_from", n.path("effective_from").asText(""));
                        items.add(m);
                    } catch (JacksonException ignored) {
                        // 坏行跳过
                    }
                });
            } catch (IOException e) {
                log.error("读法条库失败 {}", f, e);
            }
        }
        return ResponseEntity.ok(Map.of("items", items, "total", items.size(), "normFile", file));
    }

    // ------------------------------------------------------------------

    private String me(HttpServletRequest req) {
        return PassphraseAuthFilter.currentUser(req);
    }

    private ResponseEntity<String> requireAdmin(HttpServletRequest req) {
        String user = me(req);
        if (user == null) return ResponseEntity.status(HttpStatus.FORBIDDEN).body("未登录");
        if (auth.isAdmin(user)) return null;
        DbAuthService db = dbAuth.getIfAvailable();
        if (db != null && db.available()
            && db.findUser(user).map(UserRecord::isAdmin).orElse(false)) return null;
        return ResponseEntity.status(HttpStatus.FORBIDDEN).body("需要管理员权限");
    }

    private boolean isLastAdmin(DbAuthService db, String username) {
        return db.users().countEnabledAdmins() <= 1
            && db.findUser(username).map(UserRecord::isAdmin).orElse(false);
    }

    private ResponseEntity<?> error(HttpStatus status, String message) {
        return ResponseEntity.status(status).body(Map.of("error", status.name(), "message", message));
    }

    /** 法条 tags：可能是 JSON 数组，也可能是 Python repr 风格的字符串 "['a', 'b']"。 */
    private List<String> parseTagsValue(JsonNode t) {
        List<String> out = new ArrayList<>();
        if (t == null) return out;
        if (t.isArray()) {
            for (JsonNode x : t) if (x.isTextual()) out.add(x.asText());
            return out;
        }
        if (t.isTextual()) {
            String s = t.asText().replace("[", "").replace("]", "").replace("'", "");
            for (String part : s.split(",")) {
                String v = part.trim();
                if (!v.isEmpty()) out.add(v);
            }
        }
        return out;
    }

    private List<JsonNode> auditRecords() {
        Path f = props.auditFilePath();
        if (!Files.isRegularFile(f)) return List.of();
        List<JsonNode> out = new ArrayList<>();
        try {
            for (String line : Files.readAllLines(f, StandardCharsets.UTF_8)) {
                if (line.isBlank()) continue;
                try {
                    out.add(mapper.readTree(line));
                } catch (JacksonException bad) {
                    // 坏行跳过
                }
            }
        } catch (IOException e) {
            log.error("读审计失败：{}", f, e);
        }
        Collections.reverse(out);
        return out;
    }
}
