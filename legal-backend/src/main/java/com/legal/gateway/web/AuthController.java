package com.legal.gateway.web;

import com.legal.gateway.auth.DbAuthService;
import com.legal.gateway.auth.PassphraseAuthFilter;
import com.legal.gateway.db.UserRecord;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.beans.factory.annotation.Value;

import java.util.LinkedHashMap;
import java.util.Map;

/** 身份端点：whoami 是探针（不在白名单），login 在白名单，logout 带 token。 */
@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {

    private final ObjectProvider<DbAuthService> dbAuth;

    /** 评委免登录演示开关：默认关，比赛时在 application-local.yml 打开。 */
    @Value("${legal.auth.demo-enabled:false}")
    private boolean demoEnabled;

    public AuthController(ObjectProvider<DbAuthService> dbAuth) {
        this.dbAuth = dbAuth;
    }

    public record LoginRequest(String username, String password) {}
    public record DemoRequest(String role, String password) {}

    /** 评委账号固定名（独立于 admin / 普通用户，受最高保护，不能被改动） */
    private static final String JUDGE_USER = "judge_user";
    private static final String JUDGE_ADMIN = "judge_admin";

    /** 前端据此决定要不要显示"评委体验"入口（公开，不含敏感信息）。 */
    @GetMapping("/demo-enabled")
    public Map<String, Object> demoEnabled() {
        return Map.of("enabled", demoEnabled);
    }

    /**
     * 评委演示入口：输入密钥 + 选择角色（admin / user），用**独立的评委账号**登录。
     * ★ 评委账号固定为 judge_user / judge_admin，绝不复用 admin 或普通用户账号。
     * ★ 密钥就是评委账号密码（BCrypt 校验），只有 legal.auth.demo-enabled=true 时开放。
     */
    @PostMapping("/demo")
    public ResponseEntity<Map<String, Object>> demo(@RequestBody(required = false) DemoRequest body) {
        if (!demoEnabled) {
            return ResponseEntity.status(404).body(Map.of("error", "NOT_FOUND", "message", "演示入口未开启"));
        }
        DbAuthService db = dbAuth.getIfAvailable();
        if (db == null || !db.available()) {
            return ResponseEntity.status(503).body(Map.of("error", "AUTH_DB_UNAVAILABLE", "message", "数据库未就绪"));
        }
        String role = body == null || body.role() == null ? "" : body.role();
        String key = body == null ? null : body.password();
        String judgeAccount = "admin".equalsIgnoreCase(role) ? JUDGE_ADMIN : JUDGE_USER;
        // 密钥错误 → 401，与正常登录同一口径
        if (key == null || !db.verifyPassword(judgeAccount, key)) {
            return ResponseEntity.status(401).body(Map.of("error", "BAD_CREDENTIALS", "message", "密钥错误"));
        }
        DbAuthService.LoginResult result = db.issueDemoToken(judgeAccount);
        if (result == null) {
            return ResponseEntity.status(500).body(Map.of("error", "DEMO_ACCOUNT_MISSING", "message", "评委账号缺失"));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("token", result.token());
        out.put("user", result.user().username());
        out.put("displayName", result.user().label());
        out.put("role", result.user().role());
        return ResponseEntity.ok(out);
    }

    /**
     * 用户名 + 密码换 token。库没配好返回 503 + 明确提示（不是含糊的 401）。
     */
    @PostMapping("/login")
    public ResponseEntity<Map<String, Object>> login(@RequestBody(required = false) LoginRequest body) {
        DbAuthService db = dbAuth.getIfAvailable();
        if (db == null || !db.available()) {
            return ResponseEntity.status(503).body(Map.of(
                "error", "AUTH_DB_UNAVAILABLE",
                "message", "数据库登录尚未配置好，请联系管理员。"));
        }
        if (body == null || body.username() == null || body.password() == null) {
            return ResponseEntity.status(400).body(Map.of("error", "BAD_REQUEST", "message", "请提供用户名和密码"));
        }
        DbAuthService.LoginResult result = db.login(body.username(), body.password());
        // ★ login 失败返回 null，必须判空，否则 NPE → 500 而不是 401
        if (result == null || !result.ok()) {
            return ResponseEntity.status(401).body(Map.of(
                "error", "BAD_CREDENTIALS", "message", "用户名或密码错误"));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("token", result.token());
        out.put("user", result.user().username());
        out.put("displayName", result.user().label());
        out.put("role", result.user().role());
        return ResponseEntity.ok(out);
    }

    @PostMapping("/logout")
    public ResponseEntity<Map<String, Object>> logout(HttpServletRequest req) {
        DbAuthService db = dbAuth.getIfAvailable();
        if (db != null) db.logout(req.getHeader(PassphraseAuthFilter.TOKEN_HEADER));
        return ResponseEntity.ok(Map.of("ok", true));
    }

    @GetMapping("/whoami")
    public Map<String, Object> whoami(HttpServletRequest req) {
        String me = PassphraseAuthFilter.currentUser(req);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("user", me == null ? "" : me);
        out.put("authenticated", me != null);
        out.put("dbUser", PassphraseAuthFilter.isDbUser(req));
        if (me != null && PassphraseAuthFilter.isDbUser(req)) {
            DbAuthService db = dbAuth.getIfAvailable();
            if (db != null) {
                db.findUser(me).ifPresent(u -> {
                    out.put("role", u.role());
                    out.put("displayName", u.label());
                });
            }
        }
        return out;
    }
}
