package com.legal.gateway.auth;

import com.legal.gateway.db.SessionRepository;
import com.legal.gateway.db.UserRecord;
import com.legal.gateway.db.UserRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Optional;

/**
 * 数据库认证：用户名 + 密码 → token，token → 用户。
 * 只在配了 spring.datasource.url 时存在，否则优雅降级到旧口令模式。
 */
@Service
@ConditionalOnProperty(name = "spring.datasource.url")
public class DbAuthService {

    private static final Logger log = LoggerFactory.getLogger(DbAuthService.class);
    private static final long TOKEN_TTL_HOURS = 24;

    private final UserRepository users;
    private final SessionRepository sessions;
    private final BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
    private final SecureRandom random = new SecureRandom();

    public DbAuthService(UserRepository users, SessionRepository sessions) {
        this.users = users;
        this.sessions = sessions;
    }

    public boolean available() {
        boolean ready = users.tableReady();
        if (!ready) log.warn("用户表未就绪，数据库登录不可用。请执行 db/schema.sql。");
        return ready;
    }

    public record LoginResult(String token, UserRecord user) {
        public boolean ok() { return token != null && user != null; }
    }

    /** 失败返回 null，不区分"没这个用户"/"密码错"/"禁用"。 */
    public LoginResult login(String username, String password) {
        if (username == null || username.isBlank() || password == null || password.isEmpty()) return null;
        Optional<UserRecord> found = users.findByUsername(username.trim());
        if (found.isEmpty()) return null;
        UserRecord u = found.get();
        if (!u.enabled() || !encoder.matches(password, u.passwordHash())) return null;

        byte[] bytes = new byte[32];
        random.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        sessions.purgeExpired(Instant.now());
        sessions.save(sha256(token), u.username(), Instant.now().plus(TOKEN_TTL_HOURS, ChronoUnit.HOURS));
        return new LoginResult(token, u);
    }

    /** 校验某账号的密码是否正确（评委入口用密钥登录时验证）。 */
    public boolean verifyPassword(String username, String raw) {
        if (username == null || raw == null) return false;
        return users.findByUsername(username)
            .map(u -> u.enabled() && encoder.matches(raw, u.passwordHash()))
            .orElse(false);
    }

    /** 按用户名签发 token（评委入口：校验密钥后调用）。 */
    public LoginResult issueDemoToken(String username) {
        Optional<UserRecord> found = users.findByUsername(username);
        if (found.isEmpty() || !found.get().enabled()) return null;
        UserRecord u = found.get();
        byte[] bytes = new byte[32];
        random.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        sessions.purgeExpired(Instant.now());
        sessions.save(sha256(token), u.username(), Instant.now().plus(TOKEN_TTL_HOURS, ChronoUnit.HOURS));
        return new LoginResult(token, u);
    }

    /** 按角色签发演示 token：不依赖固定账号名，改用"该角色下第一个启用账号"。 */
    public LoginResult issueDemoTokenByRole(String role) {
        Optional<UserRecord> found = users.findFirstByRole(role);
        if (found.isEmpty()) return null;
        UserRecord u = found.get();
        byte[] bytes = new byte[32];
        random.nextBytes(bytes);
        String token = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        sessions.purgeExpired(Instant.now());
        sessions.save(sha256(token), u.username(), Instant.now().plus(TOKEN_TTL_HOURS, ChronoUnit.HOURS));
        return new LoginResult(token, u);
    }

    /**
     * 校验 token 并按"空闲超时"语义续期：每次有效请求把过期时间顺延 24 小时。
     * 也就是说只有"连续 24 小时没有任何带 token 的请求"才会登出，
     * 而不是"登录后满 24 小时就登出"（那会在用户正用着的时候突然被踢）。
     *
     * <p>续期带 expires_at > now 条件， expired 的 token 不会被一次迟到请求复活。
     */
    public String resolveUser(String token) {
        if (token == null || token.isBlank()) return null;
        String hash = sha256(token);
        Instant now = Instant.now();
        String user = sessions.resolveUser(hash, now);
        if (user != null) {
            sessions.refresh(hash, now, now.plus(TOKEN_TTL_HOURS, ChronoUnit.HOURS));
        }
        return user;
    }

    public Optional<UserRecord> findUser(String username) {
        return users.findByUsername(username);
    }

    public void logout(String token) {
        if (token != null) sessions.delete(sha256(token));
    }

    public String encodePassword(String raw) {
        return encoder.encode(raw);
    }

    public List<UserRecord> listUsers() { return users.listAll(); }
    public UserRepository users() { return users; }

    private static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(
                MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 不可用", e);
        }
    }
}
