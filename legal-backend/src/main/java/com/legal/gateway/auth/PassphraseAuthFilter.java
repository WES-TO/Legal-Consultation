package com.legal.gateway.auth;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.filter.OncePerRequestFilter;
import tools.jackson.databind.ObjectMapper;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Map;

/**
 * 访问口令闸门 —— **本项目里第一个 Filter**，所以下面三条约束要一次说清楚。
 *
 * <p>它只做一件事：{@code /api/**} 的请求必须带一个有效口令，否则 401。
 * 身份由口令表反查得到（见 {@link UserDirectory}），**不信任请求里任何自称的身份字段**。
 *
 * <h2>★ 三条硬约束，一条都不能破</h2>
 *
 * <p>这个项目已经被"缓冲"坑过两次（{@code ResponseEntity<StreamingResponseBody>}、
 * 上游 {@code ServletOutputStream} 的 8KB 缓冲），而 SSE 的可用性完全建立在
 * 「逐字节读 → 立即 flush → 到达浏览器」上。所以：
 *
 * <ol>
 *   <li><b>只读请求头，绝不碰请求体。</b>控制器还要靠 {@code @RequestBody} 读它。</li>
 *   <li><b>成功路径必须把原始 request/response 原样传给 {@code chain.doFilter}</b>：
 *       不包装 response、不调 {@code getOutputStream()} / {@code getWriter()}、
 *       不动 {@code setBufferSize}。任何一层包装都会把 flush 吃掉，
 *       表现是"所有事件在 40 秒后一起到达"，而日志上一切正常。</li>
 *   <li><b>只有失败路径才写响应</b> —— 那时请求还没进控制器，怎么写都无所谓。</li>
 * </ol>
 *
 * <p>另外 {@link #shouldNotFilterAsyncDispatch()} 保持 true（也是父类默认值，这里显式写出来
 * 是为了挡住后人误改）：SSE 响应走 ASYNC 分发，第二次分发不该再鉴权 —— 既没必要，
 * 也容易在 request attribute 已清空的时机上踩空。
 *
 * <p>关于虚拟线程（{@code spring.threads.virtual.enabled: true}）：**不影响过滤器的注册方式
 * 或语义**。虚拟线程换的是请求处理的执行器，Filter 链仍是同步、同线程、{@code doFilter} 前后
 * 包住的。所以这里用最简单的 {@code @Component} 自动注册（映射到 {@code /*}），
 * 不需要 {@code FilterRegistrationBean} —— 本项目没有第二个过滤器要抢顺序。
 */
@Component
public class PassphraseAuthFilter extends OncePerRequestFilter {

    /**
     * 与前端约定的自定义头。
     *
     * <p>★ 刻意<b>不用 {@code Authorization}</b>：一个带 {@code WWW-Authenticate} 的 401
     * 会触发浏览器的原生登录弹窗，它会盖住我们自己的解锁界面 —— 用户看到的是一个
     * 无法输入中文、也无法给出提示的系统弹窗。用自定义头就完全没有这个副作用。
     */
    public static final String HEADER = "X-Legal-Pass";

    /**
     * 解出来的用户名挂在 request attribute 上 —— <b>身份在网关内部只走这一条路。</b>
     *
     * <p>别改成"从请求体里读 user 字段"：那等于让客户端自称身份。
     * 转发给 Python 时写进 body 的那个 user，是控制器从**这个 attribute** 取出来覆盖进去的。
     */
    public static final String USER_ATTR = "legal.user";
    /** 数据库会话 token 头，优先于旧口令。 */
    public static final String TOKEN_HEADER = "X-Legal-Token";
    /** 身份是否来自数据库用户（管理员角色只在数据库里）。 */
    public static final String DB_USER_ATTR = "legal.dbUser";

    private final AuthProperties props;
    private final UserDirectory users;
    private final ObjectMapper mapper;
    private final org.springframework.beans.factory.ObjectProvider<DbAuthService> dbAuth;

    public PassphraseAuthFilter(AuthProperties props, UserDirectory users, ObjectMapper mapper,
                                org.springframework.beans.factory.ObjectProvider<DbAuthService> dbAuth) {
        this.props = props;
        this.users = users;
        this.mapper = mapper;
        this.dbAuth = dbAuth;
    }

    /** 当前请求的身份；闸门关着或没通过鉴权时为 {@code null}。 */
    public static String currentUser(HttpServletRequest req) {
        Object v = req.getAttribute(USER_ATTR);
        return v instanceof String s ? s : null;
    }

    /** 当前请求是否数据库用户。 */
    public static boolean isDbUser(HttpServletRequest req) {
        return Boolean.TRUE.equals(req.getAttribute(DB_USER_ATTR));
    }

    @Override
    protected void doFilterInternal(HttpServletRequest req, HttpServletResponse resp,
                                    FilterChain chain) throws ServletException, IOException {
        if (!props.enabled() || isExempt(req)) {
            chain.doFilter(req, resp);          // ★ 原样传递，零包装
            return;
        }

        // 数据库 token 优先，退回旧口令（迁移期两套身份并存）
        String user = null;
        boolean dbUser = false;
        DbAuthService db = dbAuth.getIfAvailable();
        if (db != null && db.available()) {
            user = db.resolveUser(req.getHeader(TOKEN_HEADER));
            dbUser = user != null;
        }
        if (user == null) {
            user = users.resolve(req.getHeader(HEADER));
        }
        if (user == null) {
            writeUnauthorized(resp);
            return;                              // ★ 不放行
        }

        req.setAttribute(USER_ATTR, user);
        req.setAttribute(DB_USER_ATTR, dbUser);
        chain.doFilter(req, resp);               // ★ 同样原样传递
    }

    @Override
    protected boolean shouldNotFilterAsyncDispatch() {
        return true;
    }

    /**
     * 白名单。**尽量短** —— 白名单长成一张黑洞是这类闸门最常见的死法。
     *
     * <p>放行的两类：
     * <ul>
     *   <li><b>非 {@code /api/} 的一切</b>：静态资源、{@code index.html}、SPA 路由回退。
     *       不放行的话连解锁界面都加载不出来 —— 它自己就是前端的一部分。</li>
     *   <li><b>{@code /api/v1/health}</b>：系统状态页在"还没登录"时就该能看，
     *       否则用户没法先判断"是服务没起来还是口令不对"。它只回服务健康与库条数，
     *       不含任何咨询内容。</li>
     * </ul>
     *
     * <p>⚠️ {@code /api/v1/norms}（法条库浏览）**不破例**：它虽然只读法条、不含案情，
     * 但为它开一个口子就等于承认"可以按内容敏感性逐个谈"，下一个人会拿这个方法去谈
     * {@code /reports}。前端反正每个请求都带头，放行它没有任何收益。
     */
    private boolean isExempt(HttpServletRequest req) {
        String path = req.getRequestURI();
        if (!path.startsWith("/api/")) {
            return true;
        }
        // ★ 这两个必须在白名单：health 供未登录看状态，login 供未登录的人登录。
        //   login 自己校验用户名密码，安全性由 DbAuthService 负责，不靠这个闸门。
        return "/api/v1/health".equals(path)
            || "/api/v1/auth/login".equals(path)
            || "/api/v1/auth/demo".equals(path)
            || "/api/v1/auth/demo-enabled".equals(path);
    }

    private void writeUnauthorized(HttpServletResponse resp) throws IOException {
        resp.setStatus(HttpServletResponse.SC_UNAUTHORIZED);
        resp.setContentType(MediaType.APPLICATION_JSON_VALUE);
        resp.setCharacterEncoding(StandardCharsets.UTF_8.name());
        // 形状必须是 {message}：前端 src/api/client.ts 的 post/get 就是读这个字段，
        // 拿不到 message 时用户只会看到一个光秃秃的 "HTTP 401"。
        resp.getWriter().write(mapper.writeValueAsString(Map.of(
            "error", "UNAUTHORIZED",
            "message", "访问口令无效或未提供")));
    }
}
