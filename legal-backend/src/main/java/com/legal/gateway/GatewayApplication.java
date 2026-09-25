package com.legal.gateway;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;

/**
 * 法律咨询系统 · Java 网关。
 *
 * <p>架构：{@code Vue → 本网关(:8080) → Python 分析服务(:8000) → Ollama(:11434)}
 *
 * <p>它只做三件事：<b>转发字节、聚合健康、读文件</b>。
 * 所有业务逻辑（BM25 检索、规则引擎、校验闸门、渲染）仍在 Python 侧，
 * 见 {@code B:\demo\Legal Consultation\api.py} 与 {@code mvp/}。
 *
 * <p>启动：{@code mvn spring-boot:run}
 */
@SpringBootApplication
@ConfigurationPropertiesScan
public class GatewayApplication {

    public static void main(String[] args) {
        SpringApplication.run(GatewayApplication.class, args);
    }
}
