package com.legal.gateway.web;

import com.legal.gateway.auth.DbAuthService;
import com.legal.gateway.auth.PassphraseAuthFilter;
import com.legal.gateway.db.ReportRepository;
import com.legal.gateway.db.UserFeatureRepository;
import com.legal.gateway.db.UserRecord;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 用户级功能：收藏 + 反馈（用户端）。管理端部分在 AdminController。
 * 身份一律从 request attribute 取（网关键权写入），不接受客户端自称。
 */
@RestController
@RequestMapping("/api/v1")
public class UserFeatureController {

    private final ObjectProvider<UserFeatureRepository> features;
    private final ObjectProvider<ReportRepository> reports;
    private final ObjectProvider<DbAuthService> dbAuth;

    public UserFeatureController(ObjectProvider<UserFeatureRepository> features,
                                 ObjectProvider<ReportRepository> reports,
                                 ObjectProvider<DbAuthService> dbAuth) {
        this.features = features;
        this.reports = reports;
        this.dbAuth = dbAuth;
    }

    private UserFeatureRepository repo() {
        var r = features.getIfAvailable();
        return r != null && r.tableReady() ? r : null;
    }

    private String me(HttpServletRequest req) {
        return PassphraseAuthFilter.currentUser(req);
    }

    private boolean isAdmin(String user) {
        if (user == null) return false;
        DbAuthService db = dbAuth.getIfAvailable();
        return db != null && db.available()
            && db.findUser(user).map(UserRecord::isAdmin).orElse(false);
    }

    // ================= 收藏 =================

    public record FavoriteBody(String reportName) {}

    @PostMapping("/favorites")
    public ResponseEntity<?> addFavorite(@RequestBody(required = false) FavoriteBody body,
                                         HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        UserFeatureRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "收藏功能暂不可用");
        String name = body == null ? null : body.reportName();
        if (name == null || name.isBlank()) return error(HttpStatus.BAD_REQUEST, "缺少报告名");
        r.addFavorite(user, name.trim());
        return ResponseEntity.ok(Map.of("reportName", name.trim(), "favorited", true));
    }

    @DeleteMapping("/favorites/{name}")
    public ResponseEntity<?> removeFavorite(@PathVariable String name, HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        UserFeatureRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "收藏功能暂不可用");
        r.removeFavorite(user, name);
        return ResponseEntity.ok(Map.of("reportName", name, "favorited", false));
    }

    @GetMapping("/favorites")
    public ResponseEntity<?> listFavorites(HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        UserFeatureRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "收藏功能暂不可用");
        ReportRepository rr = reports.getIfAvailable();
        List<Map<String, Object>> items = new ArrayList<>();
        for (String name : r.favoriteNames(user)) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("name", name);
            // 报告可能已被删（软删除），仍展示收藏项，只是标注
            if (rr != null && rr.tableReady()) {
                rr.findByName(name).ifPresent(row -> {
                    item.put("query", row.query());
                    item.put("ts", row.ts());
                    item.put("mode", row.mode());
                    item.put("owner", row.owner());
                    item.put("deleted", row.deleted());
                });
            }
            items.add(item);
        }
        return ResponseEntity.ok(Map.of("items", items, "total", items.size()));
    }

    /** 当前用户是否收藏了某份报告（报告详情页用）。 */
    @GetMapping("/favorites/check/{name}")
    public ResponseEntity<?> checkFavorite(@PathVariable String name, HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        UserFeatureRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "收藏功能暂不可用");
        return ResponseEntity.ok(Map.of("favorited", r.isFavorite(user, name)));
    }

    // ================= 反馈 =================

    public record FeedbackBody(String content) {}

    @PostMapping("/feedback")
    public ResponseEntity<?> submitFeedback(@RequestBody(required = false) FeedbackBody body,
                                            HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        UserFeatureRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "反馈功能暂不可用");
        String content = body == null ? null : body.content();
        if (content == null || content.isBlank()) return error(HttpStatus.BAD_REQUEST, "反馈内容不能为空");
        content = content.trim();
        if (content.length() > 2000) return error(HttpStatus.BAD_REQUEST, "反馈内容最多 2000 字");
        long id = r.addFeedback(user, content);
        return ResponseEntity.ok(Map.of("id", id, "submitted", true));
    }

    @GetMapping("/feedback")
    public ResponseEntity<?> myFeedback(HttpServletRequest req) {
        String user = me(req);
        if (user == null) return error(HttpStatus.UNAUTHORIZED, "请先登录");
        UserFeatureRepository r = repo();
        if (r == null) return error(HttpStatus.SERVICE_UNAVAILABLE, "反馈功能暂不可用");
        return ResponseEntity.ok(Map.of("items", r.feedbackByUser(user)));
    }

    private ResponseEntity<?> error(HttpStatus status, String message) {
        return ResponseEntity.status(status).body(Map.of("error", status.name(), "message", message));
    }
}
