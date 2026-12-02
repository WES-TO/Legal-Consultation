package com.legal.gateway.db;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.time.LocalDate;
import java.util.Collections;
import java.util.List;
import java.util.Map;

/**
 * 法律智能体的对话记录与每日配额。
 *
 * <h2>★ 为什么配额单独存一张表</h2>
 * 最初配额是"数 chat_message 里今天的 user 条数"算出来的，于是用户点一次
 * 「清空对话」把消息删掉，配额就跟着归零 —— 清空一下就能绕过限额。
 * 现在配额存在 {@code agent_quota}，<b>与对话记录解耦</b>：
 * 清空聊天只删记录，不动额度。
 *
 * <h2>★ 日期口径</h2>
 * 一律用调用方传来的 {@link LocalDate}（JVM 默认时区），<b>不用 SQL 的 CURDATE()</b>：
 * 数据库时区与应用时区不一致时（容器、云数据库很常见），CURDATE() 会在
 * 凌晨到早上 8 点之间算成"昨天"，表现为次数莫名其妙提前重置。
 */
@Repository
@ConditionalOnProperty(name = "spring.datasource.url")
public class ChatRepository {

    private final JdbcTemplate jdbc;

    public ChatRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public boolean tableReady() {
        try {
            Integer n = jdbc.queryForObject(
                "SELECT COUNT(*) FROM information_schema.tables "
                    + "WHERE table_schema = DATABASE() "
                    + "AND table_name IN ('chat_message', 'agent_quota')", Integer.class);
            return n != null && n >= 2;
        } catch (Exception e) {
            return false;
        }
    }

    // ---------------- 对话记录 ----------------

    public long append(String username, String role, String content) {
        jdbc.update("INSERT INTO chat_message (username, role, content) VALUES (?, ?, ?)",
            username, role, content);
        Long id = jdbc.queryForObject("SELECT LAST_INSERT_ID()", Long.class);
        return id == null ? 0 : id;
    }

    /** 用户侧最近 N 条历史（只看<b>未被自己删除</b>的）。 */
    public List<Map<String, Object>> recent(String username, int limit) {
        List<Map<String, Object>> rows = jdbc.queryForList(
            "SELECT id, role, content, created_at FROM chat_message "
                + "WHERE username = ? AND deleted = 0 ORDER BY id DESC LIMIT ?",
            username, Math.max(1, Math.min(limit, 200)));
        // 倒序取回后再翻正，SQL 端用 LIMIT 才能走索引
        Collections.reverse(rows);
        return rows;
    }

    /**
     * 用户"清空对话"：<b>软删除</b> —— 只把 deleted 置 1。
     *
     * <p>★ 不物理删除的理由：删掉的对话是"用户做过什么"的记录，
     * 管理端需要能回看（并明确标注"已被用户删除"）。物理删掉就等于
     * 让用户拥有了抹除审计痕迹的能力 —— 而审计一旦可以单方面抹除就不叫审计了。
     *
     * <p>配额不受影响（在 agent_quota 里独立记账）。
     */
    public void clear(String username) {
        jdbc.update("UPDATE chat_message SET deleted = 1 WHERE username = ? AND deleted = 0", username);
    }

    // ---------------- 每日配额 ----------------

    /**
     * 今天已用次数。没有记录（新用户当天第一次）= 0。
     *
     * <p>★ 用 query 取列表而不是 queryForObject：后者在结果 0 行时会抛
     * {@code EmptyResultDataAccessException} —— 新用户第一次打开法宝就直接 500。
     */
    public int used(String username, LocalDate date) {
        List<Integer> rows = jdbc.query(
            "SELECT used_count FROM agent_quota WHERE username = ? AND usage_date = ?",
            (rs, i) -> rs.getInt("used_count"), username, date);
        return rows.isEmpty() ? 0 : rows.get(0);
    }

    /**
     * 原子占用一次配额。满额返回 false，成功返回 true。
     *
     * <p>★ 用一条条件 UPDATE 完成"检查 + 自增"，不要先查后写：
     * 两个并发请求都读到 29 再各自 +1，就会突破上限。
     *
     * <p>顺序：先确保今天的行存在（INSERT IGNORE），再做条件自增 ——
     * 否则行不存在时 UPDATE 影响 0 行，会被误判成"满额"。
     */
    public boolean tryConsume(String username, LocalDate date, int limit) {
        jdbc.update("INSERT IGNORE INTO agent_quota (username, usage_date, used_count) "
            + "VALUES (?, ?, 0)", username, date);
        int rows = jdbc.update(
            "UPDATE agent_quota SET used_count = used_count + 1 "
                + "WHERE username = ? AND usage_date = ? AND used_count < ?",
            username, date, limit);
        return rows > 0;
    }

    /** 退还一次（模型调用失败时用）：扣回去，并防止扣成负数。 */
    public void release(String username, LocalDate date) {
        jdbc.update("UPDATE agent_quota SET used_count = used_count - 1 "
            + "WHERE username = ? AND usage_date = ? AND used_count > 0", username, date);
    }

    /** 管理端统计：各用户今日已用次数。 */
    public List<Map<String, Object>> todayByUser(LocalDate date) {
        return jdbc.queryForList(
            "SELECT username, used_count AS used FROM agent_quota "
                + "WHERE usage_date = ? ORDER BY used_count DESC", date);
    }

    public long countAll() {
        Long n = jdbc.queryForObject("SELECT COUNT(*) FROM chat_message", Long.class);
        return n == null ? 0 : n;
    }

    // ---------------- 管理端 ----------------

    /**
     * 管理端：查看对话记录。username 为空 = 全部用户。
     * <b>包含被用户删除的记录</b>（deleted=1），前端用删除线标注。
     */
    public List<Map<String, Object>> listAll(String username, int limit) {
        String base = "SELECT id, username, role, content, deleted, created_at FROM chat_message ";
        if (username == null || username.isBlank()) {
            return jdbc.queryForList(base + "ORDER BY id DESC LIMIT ?",
                Math.max(1, Math.min(limit, 500)));
        }
        return jdbc.queryForList(base + "WHERE username = ? ORDER BY id DESC LIMIT ?",
            username.trim(), Math.max(1, Math.min(limit, 500)));
    }

    /**
     * 用户删除<b>单条</b>对话（软删除，只能删自己的）。
     *
     * <p>若删的是一条提问，<b>连带把紧随其后的那条回答一起删掉</b>：
     * 只删提问会留下一段没有问题的孤立回答，既难看，也会让下一轮的
     * 上下文变成"assistant 自说自话"。删回答则只删它自己
     * （可能用户只是不满意这一条答案）。
     *
     * @return 实际软删的条数（0 = 不是自己的或不存在）
     */
    public int userDeleteOne(String username, long id) {
        List<Map<String, Object>> rows = jdbc.queryForList(
            "SELECT role FROM chat_message WHERE id = ? AND username = ?", id, username);
        if (rows.isEmpty()) return 0;
        String role = String.valueOf(rows.get(0).get("role"));

        int n = jdbc.update("UPDATE chat_message SET deleted = 1 WHERE id = ? AND username = ?",
            id, username);
        if ("user".equals(role)) {
            // 紧邻的下一条（同用户、未删、id 更大）视为这一轮的回答
            n += jdbc.update(
                "UPDATE chat_message SET deleted = 1 "
                    + "WHERE username = ? AND role = 'assistant' AND deleted = 0 AND id > ? "
                    + "ORDER BY id LIMIT 1", username, id);
        }
        return n;
    }

    /** 管理端：物理删除单条（管理员明确要抹掉一条，与用户的软删不同）。 */
    public int deleteById(long id) {
        return jdbc.update("DELETE FROM chat_message WHERE id = ?", id);
    }

    /** 管理端：物理清空某用户的全部记录。 */
    public int deleteByUser(String username) {
        return jdbc.update("DELETE FROM chat_message WHERE username = ?", username);
    }

    /** 管理端：重置某个用户今天的配额（运维用，比如误判或演示需要）。 */
    public int resetQuota(String username, LocalDate date) {
        return jdbc.update("UPDATE agent_quota SET used_count = 0 WHERE username = ? AND usage_date = ?",
            username, date);
    }

    /** 管理端：某用户今天的配额（无记录返回 0）。 */
    public int quotaOf(String username, LocalDate date) {
        return used(username, date);
    }
}
