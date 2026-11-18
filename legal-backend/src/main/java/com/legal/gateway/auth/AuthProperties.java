package com.legal.gateway.auth;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.util.Map;
import java.util.Set;

/**
 * 对应 application.yml 的 {@code legal.auth.*}。
 *
 * <p><b>为什么另开一个 record，而不是往 {@link com.legal.gateway.config.LegalProperties} 加字段</b>：
 * 那个是 Java record，加一个组件就会改它的构造器签名，而
 * {@code src/test/java/.../ReportPathTest.java} 里写死了 7 个实参的
 * {@code new LegalProperties(...)} —— 会直接编译失败。独立一个 record 让那个测试一行都不用改。
 *
 * @param enabled             是否开启访问闸门。
 *
 *                            <p>⚠️ <b>打开但一条口令都没配时是 fail-closed 的</b>：
 *                            所有 {@code /api/**} 一律 401，而不是"没人能过就放行"。
 *                            理由与项目其他取舍一致（"宁可不答，也不能硬答"）——
 *                            一个看起来开着、实际放行所有人的闸门比坏掉的闸门危险得多，
 *                            因为它不会有任何反馈；而 fail-closed 当场就会叫：界面打不开、
 *                            curl 返回 401，配合 {@link UserDirectory} 启动时的 ERROR 日志，
 *                            一秒钟就知道该去建 application-local.yml。这不是疏漏，是设计。
 * @param shareLegacyReports  审计里**没有归属字段**的旧记录是否对所有人可见。
 *                            默认 true = 保持改造前的行为（报告列表里照旧出现）。
 *                            改成 false 就是"旧记录谁都不显示"，但那样连自己也看不见，
 *                            而 out/ 里最多的是自己的历史 —— 所以没设成默认。
 * @param users               口令的 SHA-256 十六进制 → 用户名。**值不是明文口令。**
 *                            生成方式见 {@link UserDirectory} 的 main 方法。
 * @param admins              配置里的管理员用户名（旧口令模式用；新数据库模式看 role 字段）。
 */
@ConfigurationProperties(prefix = "legal.auth")
public record AuthProperties(
    boolean enabled,
    boolean shareLegacyReports,
    Map<String, String> users,
    Set<String> admins
) {

    public AuthProperties {
        if (users == null) users = Map.of();
        if (admins == null) admins = Set.of();
    }

    public boolean isAdmin(String user) {
        return user != null && !user.isBlank() && admins.contains(user);
    }
}
