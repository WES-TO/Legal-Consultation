package com.legal.gateway.db;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 报告主表访问（方案 B：正文 + 归属 + 元数据 + 审计摘要的单一真相）。
 *
 * <p>归属是 NOT NULL，按人隔离在这张表上用 {@code owner} 过滤完成 ——
 * 不再依赖 audit.jsonl 的 user 字段，也不再有"无归属记录全员可见"这回事。
 *
 * <h2>新报告如何入库</h2>
 * <p>Python 在 save() 里同步落盘正文 + 审计后，网关在下一次读取（列表/统计）时
 * 调 {@link #syncFromFiles(Path, Path, String)} 做增量同步：扫 audit.jsonl 和 out/*.md，
 * 把不在表里的报告连同正文入库。这样完全不侵入 SSE 透传链路（那条链路的 flush 时序是实测调出来的，不能碰）。
 */
@Repository
@ConditionalOnProperty(name = "spring.datasource.url")
public class ReportRepository {

    private static final Logger log = LoggerFactory.getLogger(ReportRepository.class);
    private static final String COLUMNS =
        "report_name, owner, markdown, ts, query_text, mode, model, confidence, charge, "
            + "passed, n_violations, elapsed_s, title, note, tags, starred, deleted, updated_at, updated_by";

    private static final RowMapper<ReportRow> ROW = (rs, n) -> new ReportRow(
        rs.getString("report_name"),
        rs.getString("owner"),
        rs.getString("markdown"),
        rs.getString("ts"),
        rs.getString("query_text"),
        rs.getString("mode"),
        rs.getString("model"),
        rs.getString("confidence"),
        rs.getString("charge"),
        rs.getObject("passed") == null ? null : rs.getBoolean("passed"),
        rs.getInt("n_violations"),
        rs.getObject("elapsed_s") == null ? null : rs.getDouble("elapsed_s"),
        rs.getString("title"),
        rs.getString("note"),
        rs.getString("tags"),
        rs.getBoolean("starred"),
        rs.getBoolean("deleted"),
        rs.getTimestamp("updated_at") == null ? null : rs.getTimestamp("updated_at").toInstant().toString(),
        rs.getString("updated_by")
    );

    /** 报告行（不含管理员专属操作，仅数据）。 */
    public record ReportRow(
        String name, String owner, String markdown, String ts, String query,
        String mode, String model, String confidence, String charge,
        Boolean passed, int nViolations, Double elapsedS,
        String title, String note, String tags, boolean starred, boolean deleted,
        String updatedAt, String updatedBy
    ) {}

    private final JdbcTemplate jdbc;
    private final ObjectMapper mapper;

    public ReportRepository(JdbcTemplate jdbc, ObjectMapper mapper) {
        this.jdbc = jdbc;
        this.mapper = mapper;
    }

    public boolean tableReady() {
        try {
            Integer n = jdbc.queryForObject(
                "SELECT COUNT(*) FROM information_schema.tables "
                    + "WHERE table_schema = DATABASE() AND table_name = 'reports'", Integer.class);
            return n != null && n > 0;
        } catch (Exception e) {
            log.warn("探报告表失败：{}", e.getMessage());
            return false;
        }
    }

    /** 审计里的 user 可能已被删除（或旧口令时代的显示名），不能直接当 owner 用。 */
    private boolean userExists(String username) {
        try {
            Integer n = jdbc.queryForObject(
                "SELECT COUNT(*) FROM users WHERE username = ?", Integer.class, username);
            return n != null && n > 0;
        } catch (Exception e) {
            return false;
        }
    }

    // ---- 查询 ----

    /** 取未删除报告。admin 传 owner=null 看全部；普通用户传自己的用户名。 */
    public List<ReportRow> list(String owner, int limit, int offset, String q) {
        StringBuilder sql = new StringBuilder("SELECT ").append(COLUMNS)
            .append(" FROM reports WHERE deleted = 0");
        List<Object> args = new ArrayList<>();
        if (owner != null) {
            sql.append(" AND owner = ?");
            args.add(owner);
        }
        if (q != null && !q.isBlank()) {
            sql.append(" AND query_text LIKE ?");
            args.add("%" + q.trim() + "%");
        }
        sql.append(" ORDER BY ts DESC LIMIT ? OFFSET ?");
        args.add(Math.max(1, Math.min(limit, 200)));
        args.add(Math.max(0, offset));
        return jdbc.query(sql.toString(), ROW, args.toArray());
    }

    /** 管理端：列全部（含已删除）。 */
    public List<ReportRow> listAll(int limit, int offset) {
        return jdbc.query("SELECT " + COLUMNS
                + " FROM reports ORDER BY ts DESC LIMIT ? OFFSET ?",
            ROW, Math.max(1, Math.min(limit, 500)), Math.max(0, offset));
    }

    public java.util.Optional<ReportRow> findByName(String name) {
        List<ReportRow> rows = jdbc.query(
            "SELECT " + COLUMNS + " FROM reports WHERE report_name = ?", ROW, name);
        return rows.stream().findFirst();
    }

    /** 统计口径：按模式、按归属、按天聚合（只读未删除）。 */
    public List<Map<String, Object>> aggregate(String groupBy) {
        String col = switch (groupBy) {
            case "owner" -> "owner";
            case "day" -> "LEFT(ts, 10)";
            default -> "COALESCE(mode, 'unknown')";
        };
        return jdbc.queryForList(
            "SELECT " + col + " AS k, COUNT(*) AS n FROM reports WHERE deleted = 0 GROUP BY " + col);
    }

    public int countAll() {
        Integer n = jdbc.queryForObject("SELECT COUNT(*) FROM reports WHERE deleted = 0", Integer.class);
        return n == null ? 0 : n;
    }

    public int countPassed() {
        Integer n = jdbc.queryForObject(
            "SELECT COUNT(*) FROM reports WHERE deleted = 0 AND passed = 1", Integer.class);
        return n == null ? 0 : n;
    }

    public int countViolations() {
        Integer n = jdbc.queryForObject(
            "SELECT COALESCE(SUM(n_violations), 0) FROM reports WHERE deleted = 0", Integer.class);
        return n == null ? 0 : n;
    }

    // ---- 写 ----

    /** 插入报告（已存在则忽略）。owner 强制非空。 */
    public int insert(ReportRow r) {
        return jdbc.update(
            "INSERT IGNORE INTO reports (report_name, owner, markdown, ts, query_text, mode, model, "
                + "confidence, charge, passed, n_violations, elapsed_s, updated_by) "
                + "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            r.name(), r.owner(), r.markdown(), r.ts(), r.query(), r.mode(), r.model(),
            r.confidence(), r.charge(), r.passed(), r.nViolations(), r.elapsedS(), r.updatedBy());
    }

    /** 更新可编辑元数据（标题/备注/标签/收藏），字段为 null 表示不改。 */
    public int updateMeta(String name, String title, String note, String tags, Boolean starred, String by) {
        StringBuilder sql = new StringBuilder("UPDATE reports SET updated_by = ?");
        List<Object> args = new ArrayList<>();
        args.add(by);
        if (title != null) { sql.append(", title = ?"); args.add(title); }
        if (note != null) { sql.append(", note = ?"); args.add(note); }
        if (tags != null) { sql.append(", tags = ?"); args.add(tags); }
        if (starred != null) { sql.append(", starred = ?"); args.add(starred); }
        sql.append(" WHERE report_name = ?");
        args.add(name);
        return jdbc.update(sql.toString(), args.toArray());
    }

    public int setOwner(String name, String owner, String by) {
        return jdbc.update("UPDATE reports SET owner = ?, updated_by = ? WHERE report_name = ?",
            owner, by, name);
    }

    /** 删除用户前把其名下报告整体转给 to（外键不允许直接删有报告的账号）。 */
    public int reassignOwner(String from, String to, String by) {
        int moved = jdbc.update(
            "UPDATE reports SET owner = ?, updated_by = ? WHERE owner = ?", to, by, from);
        // 兼容层里的旧元数据也一起转，避免留下悬空 owner
        try {
            jdbc.update("UPDATE report_meta SET owner = ?, updated_by = ? WHERE owner = ?",
                to, by, from);
        } catch (Exception ignored) {
            // 老部署可能没有 report_meta，忽略
        }
        return moved;
    }

    public int setDeleted(String name, boolean deleted, String by) {
        return jdbc.update("UPDATE reports SET deleted = ?, updated_by = ? WHERE report_name = ?",
            deleted, by, name);
    }

    // ---- 增量同步：audit.jsonl + out/*.md → reports ----

    /**
     * 扫描文件系统，把不在表里的报告入库（新报告自动纳入）。
     * 归属取审计的 user；无 user 的（CLI/旧记录）归 defaultOwner。
     */
    public synchronized int syncFromFiles(Path auditFile, Path outDir, String defaultOwner) {
        if (!tableReady() || !Files.isRegularFile(auditFile)) return 0;
        int added = 0;
        try {
            // 已有的名字，跳过
            Set<String> existing = new java.util.HashSet<>(
                jdbc.queryForList("SELECT report_name FROM reports", String.class));

            java.util.Map<String, JsonNode> auditByName = new java.util.LinkedHashMap<>();
            for (String line : Files.readAllLines(auditFile, StandardCharsets.UTF_8)) {
                if (line.isBlank()) continue;
                try {
                    JsonNode rec = mapper.readTree(line);
                    String name = rec.path("report").asText("");
                    if (!name.isBlank()) auditByName.put(name, rec);
                } catch (JacksonException bad) {
                    // 写了一半的坏行，跳过
                }
            }

            // 审计里有的 + out 目录里多出来的文件
            Set<String> names = new java.util.LinkedHashSet<>(auditByName.keySet());
            try (var stream = Files.list(outDir)) {
                stream.filter(p -> p.toString().endsWith(".md"))
                    .forEach(p -> names.add(p.getFileName().toString()));
            }

            for (String name : names) {
                if (existing.contains(name)) continue;
                Path md = outDir.resolve(name);
                if (!Files.isRegularFile(md)) continue;
                JsonNode rec = auditByName.getOrDefault(name, mapper.createObjectNode());
                String owner = rec.path("user").asText("");
                // 用户被删后审计里仍留着旧名字；外键要求 owner 必须存在。
                if (owner.isBlank() || !userExists(owner)) owner = defaultOwner;
                String tags = rec.path("tags").isArray()
                    ? mapper.writeValueAsString(rec.get("tags")) : "[]";
                ReportRow r = new ReportRow(
                    name, owner, Files.readString(md, StandardCharsets.UTF_8),
                    rec.path("ts").asText(""),
                    rec.hasNonNull("query") ? rec.get("query").asText() : null,
                    rec.hasNonNull("mode") ? rec.get("mode").asText() : null,
                    rec.hasNonNull("model") ? rec.get("model").asText() : null,
                    rec.hasNonNull("confidence") ? rec.get("confidence").asText() : null,
                    rec.hasNonNull("charge") ? rec.get("charge").asText() : null,
                    rec.hasNonNull("passed") ? rec.get("passed").asBoolean() : null,
                    rec.path("violations").isArray() ? rec.get("violations").size() : 0,
                    rec.hasNonNull("elapsed_s") ? rec.get("elapsed_s").asDouble() : null,
                    "", "", tags, false, false, null, "sync"
                );
                insert(r);
                added++;
            }
            if (added > 0) log.info("报告增量同步：新入库 {} 条", added);
        } catch (Exception e) {
            log.error("报告同步失败", e);
        }
        return added;
    }
}
