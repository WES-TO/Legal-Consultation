package com.legal.gateway.auth;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;

/**
 * 口令哈希原语 + 生成哈希的命令行入口。
 *
 * <p><b>为什么单独一个类、不放在 {@link UserDirectory} 里</b>：{@code UserDirectory} 是个
 * Spring 组件，带 slf4j 的 Logger 字段 —— 于是 {@code java -cp target/classes
 * com.legal.gateway.auth.UserDirectory 口令} 会在类初始化时因为找不到 slf4j 而抛
 * {@code NoClassDefFoundError}（实测踩到过）。运维生成哈希时不该被迫去拼一串依赖 classpath，
 * 所以把"算哈希"这件事挪到一个零依赖的类里，{@link UserDirectory} 反过来用它。
 *
 * <p>另一个好处是：{@code main} 与过滤器走的是**同一份代码**，不会出现"命令算出来的
 * 哈希和运行时算的不一样"这种最难查的错。
 */
public final class PassphraseHash {

    private PassphraseHash() {
    }

    public static String sha256Hex(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            // JDK 必然带 SHA-256。真没有的话是环境坏了 —— 绝不能静默降级成"不校验"。
            throw new IllegalStateException("JVM 缺少 SHA-256", e);
        }
    }

    /**
     * 生成一条口令的哈希，贴进 application-local.yml 用：
     *
     * <pre>
     * cd legal-backend
     * mvn -q -DskipTests package
     * java -cp target/classes com.legal.gateway.auth.PassphraseHash "你的口令"
     * </pre>
     */
    public static void main(String[] args) {
        if (args.length != 1) {
            System.err.println("用法: java -cp target/classes "
                + "com.legal.gateway.auth.PassphraseHash <口令>");
            System.err.println("输出：SHA-256 十六进制，贴进 application-local.yml 的 legal.auth.users 的键。");
            System.exit(2);
        }
        String pass = args[0];
        if (pass.length() < 16) {
            // 只提醒、不拒绝 —— 拒绝会逼着人去找绕过办法，而这里没有加盐 KDF，
            // 短口令的风险本来就是使用者自担的（见 UserDirectory 的取舍说明）。
            System.err.println("⚠️ 口令只有 " + pass.length() + " 位。这里存的是单轮 SHA-256，"
                + "不做加盐 KDF，短口令拿到哈希就能跑字典 —— 请用 16 位以上的随机串。");
        }
        System.out.println(sha256Hex(pass));
    }
}
