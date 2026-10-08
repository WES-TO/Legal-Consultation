package com.legal.gateway.web;

import com.legal.gateway.config.LegalProperties;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.ViewControllerRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * SPA 路由回退：把「不像文件路径」的 GET 请求转发到 {@code index.html}。
 *
 * <p>不配这个的话，打包后直接刷新 {@code /report/20260922-205920.md} 会 404 ——
 * 因为那个路径在服务端并不存在，它只是前端路由。开发期由 Vite dev server 负责回退，
 * 生产期（前端产物打进 jar）就得靠这里。
 *
 * <p>正则 {@code [^\.]*} 是**故意**的：带点的路径（{@code .js}、{@code .css}）一律不回退，
 * 否则静态资源找不到时会被悄悄换成 index.html，
 * 前端拿到一坨 HTML 当 JS 解析，报错信息极其难查。
 *
 * <p>★ <b>但 {@code /report/xxx.md} 是个必须开的口子。</b>报告详情页的地址就是
 * {@code /report/20260922-205920.md}（名字来自落盘文件名，见 HistoryView 的
 * {@code router.push}），**它带点**。只按上面那条通用规则走的话，这个地址在打包后
 * 刷新或转发给别人就是 404 —— 而"可分享、可刷新"恰恰是那条路由存在的理由
 * （见 {@code legal-frontend/src/router/index.ts} 里 {@code /report/:name?} 的注释）。
 * 开发期看不出来：Vite dev server 对任何路径都回退，只有真的从 jar 里托管才会暴露。
 *
 * <p>所以下面单独给 {@code /report/**} 开一条。**不去放宽上面那个通用正则** ——
 * 把 {@code [^\.]*} 改成允许点，等于同时放开了所有静态资源的失配路径，
 * 那正是这条正则要防的事。一处例外就该写成一处例外。
 */
@Configuration
public class SpaForwardConfig implements WebMvcConfigurer {

    private final LegalProperties props;

    public SpaForwardConfig(LegalProperties props) {
        this.props = props;
    }

    @Override
    public void addViewControllers(ViewControllerRegistry registry) {
        if (!props.spaEnabled()) {
            return;
        }
        // 只回退非 /api、非静态资源的路径。注意 /api 不在这里排 ——
        // 它由 @RestController 先匹配，匹配不到会落到这里变成 index.html，
        // 所以下面显式排除它，让未知的 /api 路径老老实实返回 404。
        registry.addViewController("/{path:^(?!api$)[^\\.]*}")
            .setViewName("forward:/index.html");
        registry.addViewController("/**/{path:^(?!api$)[^\\.]*}")
            .setViewName("forward:/index.html");

        // ★ 报告详情页：地址里带 .md，必须单独回退（理由见类注释）。
        //   用 {name:.+} 而不是 {name} —— 后者默认不匹配带点的整段。
        registry.addViewController("/report/{name:.+}")
            .setViewName("forward:/index.html");
    }
}
