package com.legal.gateway.web;

import com.legal.gateway.config.LegalProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.locks.ReentrantLock;

/**
 * 历史报告的可编辑元数据覆盖层（标题/备注/标签/收藏/软删除/归属）。
 *
 * <p>正文（out/*.md）和审计（append-only）都**不动** —— 正文是三道红线渲染的产物，
 * 审计是归属/配额/ETA 的真相。元数据单独存：配了库走 report_meta 表，否则退回
 * logs/report-meta.json。
 */
@Component
public class ReportMetaStore {

    private static final Logger log = LoggerFactory.getLogger(ReportMetaStore.class);
    private static final String FILE_NAME = "report-meta.json";

    private final LegalProperties props;
    private final ObjectMapper mapper;
    private final ObjectProvider<JdbcTemplate> jdbcProvider;
    private final ReentrantLock lock = new ReentrantLock();
    private Boolean useDb;

    public ReportMetaStore(LegalProperties props, ObjectMapper mapper) {
        this(props, mapper, null);
    }

    @Autowired
    public ReportMetaStore(LegalProperties props, ObjectMapper mapper,
                           ObjectProvider<JdbcTemplate> jdbcProvider) {
        this.props = props;
        this.mapper = mapper;
        this.jdbcProvider = jdbcProvider;
    }

    public record Meta(
        String title, String note, List<String> tags,
        boolean starred, boolean deleted, String owner,
        String updatedTs, String updatedBy
    ) {}

    private static final Meta EMPTY = new Meta("", "", List.of(), false, false, null, null, null);

    // ---- 公开 API ----

    public Meta view(String name) {
        Meta m = db() ? dbView(name) : fileView(name);
        return m == null ? EMPTY : m;
    }

    public boolean isDeleted(String name) {
        Meta m = db() ? dbView(name) : fileView(name);
        return m != null && m.deleted();
    }

    /** 有效归属：元数据 owner 优先，没有则返回 null（调用方回退到审计 user）。 */
    public String ownerOf(String name) {
        Meta m = db() ? dbView(name) : fileView(name);
        return m == null || m.owner() == null || m.owner().isBlank() ? null : m.owner();
    }

    public Meta update(String name, JsonNode patch, String by) {
        lock.lock();
        try {
            Meta cur = db() ? dbView(name) : fileView(name);
            if (cur == null) cur = EMPTY;
            String title = cur.title(), note = cur.note(), owner = cur.owner();
            List<String> tags = cur.tags();
            boolean starred = cur.starred();
            if (patch != null && patch.isObject()) {
                if (patch.has("title")) title = trimmed(patch.get("title"), 200);
                if (patch.has("note")) note = trimmed(patch.get("note"), 2000);
                if (patch.has("tags")) tags = cleanTags(patch.get("tags"));
                if (patch.has("starred")) {
                    JsonNode s = patch.get("starred");
                    starred = s.isBoolean() && s.asBoolean();
                }
                if (patch.has("owner")) owner = trimmed(patch.get("owner"), 64);
            }
            Meta next = new Meta(title, note, tags, starred, cur.deleted(), owner,
                Instant.now().toString(), by == null ? "" : by);
            return persist(name, next);
        } finally {
            lock.unlock();
        }
    }

    public Meta setDeleted(String name, boolean deleted, String by) {
        lock.lock();
        try {
            Meta cur = db() ? dbView(name) : fileView(name);
            if (cur == null) cur = EMPTY;
            Meta next = new Meta(cur.title(), cur.note(), cur.tags(), cur.starred(), deleted,
                cur.owner(), Instant.now().toString(), by == null ? "" : by);
            return persist(name, next);
        } finally {
            lock.unlock();
        }
    }

    /** 管理端列出所有有元数据的报告名。 */
    public List<String> allNames() {
        if (db()) {
            return jdbc().queryForList("SELECT report_name FROM report_meta ORDER BY report_name", String.class);
        }
        ObjectNode root = loadRoot();
        return new ArrayList<>(root.propertyNames());
    }

    private Meta persist(String name, Meta m) {
        return db() ? dbUpsert(name, m) : filePut(name, m);
    }

    // ---- 后端选择 ----

    private boolean db() {
        if (useDb == null) {
            useDb = false;
            if (jdbcProvider != null) {
                JdbcTemplate jdbc = jdbcProvider.getIfAvailable();
                if (jdbc != null) {
                    try {
                        Integer n = jdbc.queryForObject(
                            "SELECT COUNT(*) FROM information_schema.tables "
                                + "WHERE table_schema = DATABASE() AND table_name = 'report_meta'",
                            Integer.class);
                        useDb = n != null && n > 0;
                    } catch (Exception e) {
                        log.warn("report_meta 不可用，退回文件模式：{}", e.getMessage());
                    }
                }
            }
            log.info("报告元数据存储后端：{}", useDb ? "MySQL" : "JSON 文件");
        }
        return useDb;
    }

    private JdbcTemplate jdbc() {
        return jdbcProvider.getIfAvailable();
    }

    // ---- MySQL ----

    private Meta dbView(String name) {
        List<Meta> rows = jdbc().query(
            "SELECT title, note, tags, starred, deleted, owner, updated_ts, updated_by "
                + "FROM report_meta WHERE report_name = ?",
            (rs, n) -> new Meta(
                rs.getString("title"), rs.getString("note"), parseTags(rs.getString("tags")),
                rs.getBoolean("starred"), rs.getBoolean("deleted"), rs.getString("owner"),
                rs.getTimestamp("updated_ts") == null ? null : rs.getTimestamp("updated_ts").toInstant().toString(),
                rs.getString("updated_by")),
            name);
        return rows.stream().findFirst().orElse(null);
    }

    private Meta dbUpsert(String name, Meta m) {
        Instant ts = m.updatedTs() == null ? Instant.now() : Instant.parse(m.updatedTs());
        jdbc().update(
            "INSERT INTO report_meta (report_name, title, note, tags, starred, deleted, owner, updated_ts, updated_by) "
                + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                + "ON DUPLICATE KEY UPDATE title=VALUES(title), note=VALUES(note), tags=VALUES(tags), "
                + "starred=VALUES(starred), deleted=VALUES(deleted), owner=VALUES(owner), "
                + "updated_ts=VALUES(updated_ts), updated_by=VALUES(updated_by)",
            name, m.title(), m.note(), tagsJson(m.tags()), m.starred(), m.deleted(), m.owner(),
            LocalDateTime.ofInstant(ts, ZoneId.systemDefault()), m.updatedBy());
        return m;
    }

    private List<String> parseTags(String json) {
        if (json == null || json.isBlank()) return List.of();
        try {
            JsonNode n = mapper.readTree(json);
            List<String> out = new ArrayList<>();
            if (n.isArray()) for (JsonNode t : n) if (t.isTextual()) out.add(t.asText());
            return List.copyOf(out);
        } catch (Exception e) {
            return List.of();
        }
    }

    private String tagsJson(List<String> tags) {
        var arr = mapper.createArrayNode();
        for (String t : tags) arr.add(t);
        try {
            return mapper.writeValueAsString(arr);
        } catch (Exception e) {
            return "[]";
        }
    }

    // ---- 文件后端 ----

    private Path file() {
        return props.auditFilePath().resolveSibling(FILE_NAME);
    }

    private Meta fileView(String name) {
        return readOne(loadRoot(), name);
    }

    private Meta filePut(String name, Meta m) {
        ObjectNode root = loadRoot();
        ObjectNode e = root.putObject(name);
        e.put("title", m.title());
        e.put("note", m.note());
        e.set("tags", tagsNode(m.tags()));
        e.put("starred", m.starred());
        e.put("deleted", m.deleted());
        if (m.owner() != null) e.put("owner", m.owner());
        e.put("updated_ts", m.updatedTs() == null ? "" : m.updatedTs());
        e.put("updated_by", m.updatedBy());
        flush(root);
        return m;
    }

    private Meta readOne(ObjectNode root, String name) {
        JsonNode n = root.get(name);
        if (n == null || !n.isObject()) return null;
        List<String> tags = new ArrayList<>();
        if (n.path("tags").isArray()) for (JsonNode t : n.get("tags")) if (t.isTextual()) tags.add(t.asText());
        return new Meta(text(n, "title"), text(n, "note"), List.copyOf(tags),
            n.path("starred").asBoolean(false), n.path("deleted").asBoolean(false),
            text(n, "owner"), text(n, "updated_ts"), text(n, "updated_by"));
    }

    private ObjectNode loadRoot() {
        Path f = file();
        if (!Files.isRegularFile(f)) return mapper.createObjectNode();
        try {
            JsonNode n = mapper.readTree(Files.readString(f, StandardCharsets.UTF_8));
            if (n != null && n.isObject()) return (ObjectNode) n;
        } catch (IOException | JacksonException e) {
            log.warn("元数据文件读不出来，按空表处理：{}", f.toAbsolutePath(), e);
        }
        return mapper.createObjectNode();
    }

    private void flush(ObjectNode root) {
        Path f = file();
        Path tmp = f.resolveSibling(FILE_NAME + ".tmp");
        try {
            Files.createDirectories(f.getParent());
            Files.writeString(tmp, mapper.writeValueAsString(root), StandardCharsets.UTF_8);
            try {
                Files.move(tmp, f, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (AtomicMoveNotSupportedException e) {
                Files.move(tmp, f, StandardCopyOption.REPLACE_EXISTING);
            }
        } catch (IOException e) {
            log.error("元数据落盘失败：{}", f.toAbsolutePath(), e);
            throw new IllegalStateException("报告元数据保存失败，改动未生效", e);
        }
    }

    // ---- 工具 ----

    private static String trimmed(JsonNode v, int max) {
        String s = v != null && v.isTextual() ? v.asText().trim() : "";
        return s.length() > max ? s.substring(0, max) : s;
    }

    private JsonNode tagsNode(List<String> tags) {
        var arr = mapper.createArrayNode();
        for (String t : tags) arr.add(t);
        return arr;
    }

    private List<String> cleanTags(JsonNode v) {
        List<String> out = new ArrayList<>();
        if (v != null && v.isArray()) {
            for (JsonNode t : v) {
                if (!t.isTextual()) continue;
                String s = t.asText().trim();
                if (s.isEmpty() || s.length() > 24 || out.contains(s)) continue;
                out.add(s);
                if (out.size() == 12) break;
            }
        }
        return List.copyOf(out);
    }

    private static String text(JsonNode n, String field) {
        JsonNode v = n.get(field);
        return v == null || v.isNull() ? "" : v.asText();
    }
}
