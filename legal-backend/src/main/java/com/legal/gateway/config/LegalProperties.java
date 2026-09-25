package com.legal.gateway.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.nio.file.Path;

/**
 * 对应 application.yml 的 {@code legal.*}。
 *
 * <p>⚠️ 路径一律是**相对路径**，相对的是网关进程的工作目录（{@code B:\demo\legal-backend}）。
 * 它们指向**现有的 Python 项目**，不是拷贝 —— 见《技术栈与实施方案.md》里
 * "两份会漂移的代码"那段告警。
 *
 * <p>⚠️ <b>路径字段为什么是 String 而不是 Path</b>：Spring 绑定时会把字符串当
 * <i>资源路径</i>处理，而 {@code "../Legal Consultation/out"} 里的 {@code ..}
 * 归一化后变成 {@code null}，直接报
 * {@code The resource path [...] has been normalized to [null] which is not valid}。
 * 用 String 接住、在 {@link #outDirPath()} 这类访问器里转 Path，既绕开了这个坑，
 * 又保留了"相对路径可移植"的好处。
 *
 * @param analysisService       Python 分析服务地址（仅本机）
 * @param proxyTimeoutSeconds   转发超时。★ **必须大于** Python 的 LEGAL_LLM_TIMEOUT(600)，
 *                              否则 Java 先断连而 Python 还在烧 GPU
 * @param connectTimeoutSeconds 连接超时
 * @param outDir                报告存档目录（Python 写，网关读）
 * @param auditFile             审计日志（Python 写，网关读）
 * @param normsDir              法条库目录
 * @param spaEnabled            是否开启 SPA 路由回退
 */
@ConfigurationProperties(prefix = "legal")
public record LegalProperties(
    String analysisService,
    long proxyTimeoutSeconds,
    long connectTimeoutSeconds,
    String outDir,
    String auditFile,
    String normsDir,
    boolean spaEnabled
) {

    /** 报告存档目录的绝对路径（已归一化）。**凡是要拿它做安全校验的都必须用这个。** */
    public Path outDirPath() {
        return Path.of(outDir).toAbsolutePath().normalize();
    }

    public Path auditFilePath() {
        return Path.of(auditFile).toAbsolutePath().normalize();
    }

    public Path normsDirPath() {
        return Path.of(normsDir).toAbsolutePath().normalize();
    }
}
