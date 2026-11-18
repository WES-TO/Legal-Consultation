package com.legal.gateway.db;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneId;

/** 登录会话。token 只以 SHA-256 哈希入库。 */
@Repository
@ConditionalOnProperty(name = "spring.datasource.url")
public class SessionRepository {

    private final JdbcTemplate jdbc;

    public SessionRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public void save(String tokenHash, String username, Instant expiresAt) {
        jdbc.update(
            "INSERT INTO auth_sessions (token_hash, username, expires_at) VALUES (?, ?, ?) "
                + "ON DUPLICATE KEY UPDATE username = VALUES(username), expires_at = VALUES(expires_at)",
            tokenHash, username, LocalDateTime.ofInstant(expiresAt, ZoneId.systemDefault()));
    }

    public String resolveUser(String tokenHash, Instant now) {
        if (tokenHash == null || tokenHash.isBlank()) return null;
        var rows = jdbc.query(
            "SELECT username FROM auth_sessions WHERE token_hash = ? AND expires_at > ?",
            (rs, n) -> rs.getString("username"),
            tokenHash, LocalDateTime.ofInstant(now, ZoneId.systemDefault()));
        return rows.stream().findFirst().orElse(null);
    }

    /**
     * 滑动续期：把会话过期时间顺延。带 expires_at > now 条件，
     * 只续活会话 —— 已经过期的 token 不能因为一次迟到请求被"复活"。
     */
    public int refresh(String tokenHash, Instant now, Instant newExpiresAt) {
        if (tokenHash == null || tokenHash.isBlank()) return 0;
        return jdbc.update(
            "UPDATE auth_sessions SET expires_at = ? WHERE token_hash = ? AND expires_at > ?",
            LocalDateTime.ofInstant(newExpiresAt, ZoneId.systemDefault()),
            tokenHash,
            LocalDateTime.ofInstant(now, ZoneId.systemDefault()));
    }

    public void delete(String tokenHash) {
        if (tokenHash != null) jdbc.update("DELETE FROM auth_sessions WHERE token_hash = ?", tokenHash);
    }

    public int purgeExpired(Instant now) {
        return jdbc.update("DELETE FROM auth_sessions WHERE expires_at <= ?",
            LocalDateTime.ofInstant(now, ZoneId.systemDefault()));
    }
}
