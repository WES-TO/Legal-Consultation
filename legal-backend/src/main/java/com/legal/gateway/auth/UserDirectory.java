package com.legal.gateway.auth;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * 口令 → 用户名。**口令表里存的是口令的 SHA-256 十六进制，不是明文。**
 *
 * <p><b>为什么存哈希而不是明文</b>：口令表本来就不进仓库（在 application-local.yml，
 * 已 gitignore）。但那道防线只挡得住"误提交"，挡不住"配置文件被顺手发给别人看看"。
 * 存哈希让后一种情况不至于直接泄漏口令本身。代价是测试前要先算一次哈希 ——
 * 下面的 {@link #main} 就是为这一步准备的。
 *
 * <p><b>⚠️ 这不是一个抗离线爆破的密码方案</b>：SHA-256 单轮对短口令很弱，
 * 拿到哈希就能跑字典。本轮的威胁模型是"同事之间别互相看见报告"，不是"防对面有算力"，
 * 所以刻意不做加盐 KDF —— 那会引入"每条口令一个盐"的存储格式，为了一个不存在的
 * 攻击者把配置格式搞复杂。**换取的做法是：口令必须够长（≥16 位随机串），
 * 见 application-local.yml.example 里的要求。**
 */
@Component
public class UserDirectory {

    private static final Logger log = LoggerFactory.getLogger(UserDirectory.class);

    private final AuthProperties props;

    public UserDirectory(AuthProperties props) {
        this.props = props;
        if (props.enabled() && props.users().isEmpty()) {
            // 刻意大声：这是 fail-closed 配置下唯一能让运维立刻知道"该建文件了"的地方
            log.error("legal.auth.enabled=true，但一条访问口令都没配 —— "
                + "**所有 /api/** 请求都会返回 401**（fail-closed，不是 bug）。"
                + "口令放在不随仓库分发的 application-local.yml 里，"
                + "格式见 legal-backend/application-local.yml.example；"
                + "生成哈希： java -cp target/classes com.legal.gateway.auth.PassphraseHash <你的口令>");
        }
    }

    /**
     * 口令对不上就返回 {@code null} —— 调用方据此返回 401。**绝不回显口令，也不区分
     * "没这个口令"和"口令错"**（两者对攻击者是同一个问题，区分只会给出信息）。
     */
    public String resolve(String passphrase) {
        if (passphrase == null || passphrase.isBlank() || props.users().isEmpty()) {
            return null;
        }
        byte[] given = sha256Hex(passphrase).getBytes(StandardCharsets.US_ASCII);

        String found = null;
        for (var entry : props.users().entrySet()) {
            // ★ 必须用 MessageDigest.isEqual（常量时间）。String.equals 会在第一个
            //   不同的字符处提前返回，把"前几位对了"这种信息泄漏给能反复试的人。
            // ★ 而且**不能命中就 break** —— 提前跳出会让耗时随"命中的是第几条"变化，
            //   那本身就是可利用的信号。列表只有几个人，全遍历的代价可以忽略。
            if (MessageDigest.isEqual(
                    entry.getKey().getBytes(StandardCharsets.US_ASCII), given)) {
                found = entry.getValue();
            }
        }
        return found;
    }

    static String sha256Hex(String s) {
        return PassphraseHash.sha256Hex(s);
    }
}
