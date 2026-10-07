package com.legal.gateway.web;

import com.legal.gateway.auth.PassphraseAuthFilter;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 身份相关的端点。
 *
 * <p>{@code /api/v1/auth/whoami} <b>刻意不在白名单里</b> —— 它本身就是一个"这个口令对不对"
 * 的探针。三处用途，都不是可有可无的：
 *
 * <ol>
 *   <li><b>前端录入口令后立刻验证</b>：错口令要马上说"口令不对"，而不是让用户
 *       提交一个 60 秒的分析、等完了才发现自己没登录。</li>
 *   <li><b>界面能显示"当前是谁"</b>（历史页标"我的报告"）。"按人隔离"这件事必须
 *       对用户可见 —— 否则同事看到列表里没有自己的报告，会以为数据丢了。</li>
 *   <li><b>它是测鉴权的最小手段</b>：{@code curl -H "X-Legal-Pass: x" .../whoami}
 *       一秒就能分辨 401 与 200，不必真跑一次分析。</li>
 * </ol>
 */
@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {

    /**
     * 返回当前身份。闸门关着（{@code legal.auth.enabled: false}）时
     * {@code user} 为空串、{@code authenticated} 为 false —— 前端据此知道"不需要登录"，
     * 而不是"口令错了"。
     */
    @GetMapping("/whoami")
    public Map<String, Object> whoami(HttpServletRequest req) {
        String me = PassphraseAuthFilter.currentUser(req);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("user", me == null ? "" : me);
        out.put("authenticated", me != null);
        return out;
    }
}
