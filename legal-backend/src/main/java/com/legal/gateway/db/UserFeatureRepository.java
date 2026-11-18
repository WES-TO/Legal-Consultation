package com.legal.gateway.db;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Map;

/**
 * 用户级功能的数据访问：收藏（favorites）+ 反馈（feedback）。
 * 只在配了数据库时存在。
 */
@Repository
@ConditionalOnProperty(name = "spring.datasource.url")
public class UserFeatureRepository {

    private final JdbcTemplate jdbc;

    public UserFeatureRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public boolean tableReady() {
        try {
            Integer n = jdbc.queryForObject(
                "SELECT COUNT(*) FROM information_schema.tables "
                    + "WHERE table_schema = DATABASE() AND table_name = 'favorites'", Integer.class);
            return n != null && n > 0;
        } catch (Exception e) {
            return false;
        }
    }

    // ---------------- 收藏 ----------------

    /** 收藏一份报告（已收藏则忽略）。 */
    public int addFavorite(String username, String reportName) {
        return jdbc.update(
            "INSERT IGNORE INTO favorites (username, report_name) VALUES (?, ?)",
            username, reportName);
    }

    /** 取消收藏。 */
    public int removeFavorite(String username, String reportName) {
        return jdbc.update("DELETE FROM favorites WHERE username = ? AND report_name = ?",
            username, reportName);
    }

    public boolean isFavorite(String username, String reportName) {
        Integer n = jdbc.queryForObject(
            "SELECT COUNT(*) FROM favorites WHERE username = ? AND report_name = ?",
            Integer.class, username, reportName);
        return n != null && n > 0;
    }

    /** 某用户收藏的报告名（按收藏时间倒序）。 */
    public List<String> favoriteNames(String username) {
        return jdbc.query(
            "SELECT report_name FROM favorites WHERE username = ? ORDER BY created_at DESC",
            (rs, i) -> rs.getString("report_name"), username);
    }

    /** 管理端：所有收藏（含归属人），用于统计展示。 */
    public List<Map<String, Object>> allFavorites(int limit) {
        return jdbc.queryForList(
            "SELECT f.username, f.report_name, f.created_at, r.owner AS report_owner "
                + "FROM favorites f LEFT JOIN reports r ON r.report_name = f.report_name "
                + "ORDER BY f.created_at DESC LIMIT ?", Math.max(1, Math.min(limit, 500)));
    }

    public long countFavorites() {
        Long n = jdbc.queryForObject("SELECT COUNT(*) FROM favorites", Long.class);
        return n == null ? 0 : n;
    }

    // ---------------- 反馈 ----------------

    /** 提交反馈。 */
    public long addFeedback(String username, String content) {
        jdbc.update("INSERT INTO feedback (username, content) VALUES (?, ?)", username, content);
        Long id = jdbc.queryForObject("SELECT LAST_INSERT_ID()", Long.class);
        return id == null ? 0 : id;
    }

    /** 用户看自己的反馈。 */
    public List<Map<String, Object>> feedbackByUser(String username) {
        return jdbc.queryForList(
            "SELECT id, username, content, status, reply, created_at, updated_at "
                + "FROM feedback WHERE username = ? ORDER BY created_at DESC", username);
    }

    /** 管理端看全部反馈。 */
    public List<Map<String, Object>> allFeedback(int limit) {
        return jdbc.queryForList(
            "SELECT id, username, content, status, reply, created_at, updated_at "
                + "FROM feedback ORDER BY created_at DESC LIMIT ?", Math.max(1, Math.min(limit, 500)));
    }

    /** 管理端标记处理状态 + 回复。 */
    public int updateFeedback(long id, String status, String reply) {
        return jdbc.update(
            "UPDATE feedback SET status = ?, reply = ? WHERE id = ?", status, reply, id);
    }

    public long countFeedback() {
        Long n = jdbc.queryForObject("SELECT COUNT(*) FROM feedback", Long.class);
        return n == null ? 0 : n;
    }
}
