package com.legal.gateway.web;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
// ⚠️ Spring Boot 4 把 @AutoConfigureMockMvc 从
//    org.springframework.boot.test.autoconfigure.web.servlet 挪到了
//    org.springframework.boot.webmvc.test.autoconfigure（且不再随 starter-test 传递，
//    见 pom.xml 里那条 test 作用域的 spring-boot-webmvc-test）。
//    网上（和旧项目里）抄来的 import 在这里编译不过。
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.MockMvc;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * SPA 路由回退 —— <b>只在"前端产物真的打进 jar"之后才会暴露</b>的那一类问题。
 *
 * <p>为什么值得一张网：开发期用的是 Vite dev server，它对任何路径都回退到 index.html，
 * 所以这里所有路径在开发期<b>全是对的</b>。等产物进了 jar、由网关托管，
 * 才会发现报告详情页刷新是 404 —— 而那时人通常已经"验证过一遍"了。
 * 这正是 {@code /report/xxx.md} 那次漏掉的原因：它带点，而通用回退正则**刻意**排除带点的路径。
 *
 * <p>⚠️ 断言是<b>手写的</b>（读 {@code MockHttpServletResponse.getForwardedUrl()} 再看结尾），
 * 既不是 {@code forwardedUrl} 也不是 {@code forwardedUrlPattern} —— 两个都用不了，实测：
 * <pre>
 *   /            → index.html     （无前导斜杠）
 *   /consult     → index.html
 *   /report      → /index.html    （有前导斜杠）
 *   /report/x.md → /index.html
 * </pre>
 * 同一个应用里两种形态都会出现（走 {@code addViewController} 的和走 Spring Boot
 * 欢迎页那条路的不一样），而 {@code forwardedUrl} 是精确匹配、
 * {@code forwardedUrlPattern} 那一版又匹配不上带斜杠的那种
 * （AntPathMatcher 对通配前缀的处理不覆盖这个形状）。
 * 前导斜杠是框架内部的差别，不是这个类要管的事 —— 这里只关心"落到 index.html 上"。
 *
 * <p>⚠️ 上面这个 {@code <pre>} 块里刻意不写出那个 Ant 通配写法：它在源文件里是
 * 星号加斜杠，**会把这个块注释提前结束掉**，编译报的却是一串"非法字符 / 未结束的字符串"
 * 指着几十行之后的位置。这种错和真正的原因隔得很远，最容易查半天。
 *
 * <p>⚠️ {@code expectNotFallback} 用的路径都是**任何构建产物里都不会有**的名字。
 * 别拿 {@code /favicon.svg} 来试 —— 前端构建之后它真的存在，那条断言会因为
 * "文件在"而通过，看着绿，实际什么都没验到。
 */
@SpringBootTest
@AutoConfigureMockMvc
class SpaForwardTest {

    @Autowired
    private MockMvc mvc;

    private void expectFallback(String path) throws Exception {
        mvc.perform(get(path))
            .andExpect(status().isOk())
            .andExpect(result -> {
                String fwd = ((MockHttpServletResponse) result.getResponse()).getForwardedUrl();
                assertNotNull(fwd, path + " 没有回退 —— 页面刷新会 404");
                assertTrue(fwd.endsWith("index.html"),
                    path + " 回退到了 " + fwd + "，不是 index.html");
            });
    }

    private void expectNotFallback(String path) throws Exception {
        mvc.perform(get(path)).andExpect(status().isNotFound());
    }

    @Test
    @DisplayName("普通路由回退到 index.html")
    void plainRoutesFallBack() throws Exception {
        expectFallback("/");
        expectFallback("/consult");
        expectFallback("/history");
        expectFallback("/norms");
        expectFallback("/probe");
        expectFallback("/system");
        expectFallback("/report");
    }

    @Test
    @DisplayName("★ 报告详情页带 .md，必须回退 —— 这是唯一一处刻意的例外")
    void reportDeepLinkFallsBack() throws Exception {
        // 名字来自落盘文件名（out/20260922-205920.md），前端 router.push 用的就是这个形状。
        // 通用正则 [^\.]* 会把它挡在门外，所以 SpaForwardConfig 里单独开了一条。
        expectFallback("/report/20260922-205920.md");
        expectFallback("/report/20261008-100001.md");
    }

    @Test
    @DisplayName("带点的静态资源**不能**被回退 —— 否则前端会把 HTML 当 JS 解析")
    void dottedAssetsAreNotSwallowed() throws Exception {
        expectNotFallback("/assets/nope.js");
        expectNotFallback("/definitely-not-built.svg");
        // 报告正文只能从 /api/v1/reports/{name} 取，根路径下的 .md 不该被当成页面
        expectNotFallback("/20260922-205920.md");
    }
}
