package com.legal.gateway.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * 法律智能体配置，对应 {@code legal.agent.*}。
 *
 * <p>★ 智能体**独立于 Python 分析管线**：它直接调 DeepSeek 做自由对话，
 * 不经过检索/闸门那套结构化流程，因此配额也是独立的
 * （{@code dailyLimit} 只约束本智能体，不占用全局云端熔断的额度）。
 *
 * @param baseUrl         DeepSeek 接口地址
 * @param apiKey          密钥。**为空时智能体整体不可用**（不报错，只回一句提示）
 * @param model           模型名，默认 deepseek-chat
 * @param dailyLimit      每人每天的对话次数上限（0 = 不限）
 * @param maxTokens       单次回复的 token 上限（成本闸门）
 * @param timeoutSeconds  单次请求超时
 */
@ConfigurationProperties(prefix = "legal.agent")
public record AgentProperties(
    String baseUrl,
    String apiKey,
    String model,
    int dailyLimit,
    int maxTokens,
    int timeoutSeconds
) {
    public AgentProperties {
        if (baseUrl == null || baseUrl.isBlank()) baseUrl = "https://api.deepseek.com";
        if (model == null || model.isBlank()) model = "deepseek-chat";
        if (dailyLimit < 0) dailyLimit = 30;
        if (maxTokens <= 0) maxTokens = 1200;
        if (timeoutSeconds <= 0) timeoutSeconds = 60;
    }

    public boolean configured() {
        return apiKey != null && !apiKey.isBlank();
    }
}
