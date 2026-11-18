package com.legal.gateway.db;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Optional;

/**
 * 用户表访问。用 JdbcTemplate，不引 JPA。
 *
 * <p>★ 用 {@link ConditionalOnProperty} 而不是 ConditionalOnBean(DataSource)：
 *    后者的条件评估早于 DataSourceAutoConfiguration 注册 Bean，会误判"没配库"，
 *    导致 Bean 不创建、登录永远 503（这个坑踩过一次）。
 */
@Repository
@ConditionalOnProperty(name = "spring.datasource.url")
public class UserRepository {

    private static final Logger log = LoggerFactory.getLogger(UserRepository.class);
    private static final String COLUMNS = "username, password_hash, role, display_name, enabled, "
        + "created_at, updated_at";

    private static String ts(java.sql.Timestamp t) {
        return t == null ? null : t.toInstant().toString();
    }

    private static final RowMapper<UserRecord> ROW = (rs, n) -> new UserRecord(
        rs.getString("username"), rs.getString("password_hash"),
        rs.getString("role"), rs.getString("display_name"), rs.getBoolean("enabled"),
        ts(rs.getTimestamp("created_at")), ts(rs.getTimestamp("updated_at")));

    private final JdbcTemplate jdbc;

    public UserRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public Optional<UserRecord> findByUsername(String username) {
        if (username == null || username.isBlank()) return Optional.empty();
        List<UserRecord> rows = jdbc.query(
            "SELECT " + COLUMNS + " FROM users WHERE username = ?", ROW, username);
        return rows.stream().findFirst();
    }

    public List<UserRecord> listAll() {
        return jdbc.query("SELECT " + COLUMNS + " FROM users ORDER BY username", ROW);
    }

    public List<UserRecord> listEnabled() {
        return jdbc.query("SELECT " + COLUMNS + " FROM users WHERE enabled = 1 ORDER BY username", ROW);
    }

    /** 按角色找启用账号（演示入口用）：优先 username=role 本身，否则取该角色第一个。 */
    public java.util.Optional<UserRecord> findFirstByRole(String role) {
        // 优先取与角色同名的账号（admin 最高管理员 / user 默认用户）
        var exact = jdbc.query("SELECT " + COLUMNS + " FROM users WHERE role = ? AND enabled = 1 AND username = ?",
            ROW, role, role);
        if (!exact.isEmpty()) return java.util.Optional.of(exact.get(0));
        var any = jdbc.query("SELECT " + COLUMNS + " FROM users WHERE role = ? AND enabled = 1 ORDER BY username",
            ROW, role);
        return any.stream().findFirst();
    }

    public int insert(String username, String hash, String role, String displayName) {
        return jdbc.update(
            "INSERT INTO users (username, password_hash, role, display_name, enabled) VALUES (?, ?, ?, ?, 1)",
            username, hash, role, displayName == null ? "" : displayName);
    }

    public int updateRole(String username, String role) {
        return jdbc.update("UPDATE users SET role = ? WHERE username = ?", role, username);
    }

    public int updateEnabled(String username, boolean enabled) {
        return jdbc.update("UPDATE users SET enabled = ? WHERE username = ?", enabled, username);
    }

    public int updateDisplayName(String username, String name) {
        return jdbc.update("UPDATE users SET display_name = ? WHERE username = ?",
            name == null ? "" : name, username);
    }

    public int updatePasswordHash(String username, String hash) {
        return jdbc.update("UPDATE users SET password_hash = ? WHERE username = ?", hash, username);
    }

    public int delete(String username) {
        return jdbc.update("DELETE FROM users WHERE username = ?", username);
    }

    public int countEnabledAdmins() {
        Integer n = jdbc.queryForObject(
            "SELECT COUNT(*) FROM users WHERE role = 'admin' AND enabled = 1", Integer.class);
        return n == null ? 0 : n;
    }

    public boolean tableReady() {
        try {
            Integer n = jdbc.queryForObject(
                "SELECT COUNT(*) FROM information_schema.tables "
                    + "WHERE table_schema = DATABASE() AND table_name = 'users'", Integer.class);
            return n != null && n > 0;
        } catch (Exception e) {
            log.warn("探用户表失败：{}", e.getMessage());
            return false;
        }
    }
}
