package com.legal.gateway.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.ProxySelector;
import java.net.SocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.time.Duration;
import java.util.List;

@Configuration
public class HttpClientConfig {

    /**
     * ★ 显式禁用代理。
     *
     * <p>本机开着系统代理（mitmproxy {@code 127.0.0.1:10090}，写在注册表里）。
     * Python 侧被它坑过 —— 报的是极具误导性的 {@code 502 Bad Gateway}
     * 而不是 {@code Connection refused}。Python 那边的对策是
     * {@code httpx.Client(trust_env=False)}，这里是同一件事的 Java 写法。
     *
     * <p>Java 的 {@code HttpClient} 默认**不读** Windows 注册表的系统代理
     * （要显式设 {@code -Djava.net.useSystemProxies=true} 才读），所以默认是安全的 ——
     * <b>但别依赖"默认安全"，显式写死。</b>
     *
     * <p>验证方法：停掉 Ollama，报错应该是 {@code Connection refused} 而不是 502。
     */
    @Bean
    public HttpClient analysisHttpClient(LegalProperties props) {
        return HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(props.connectTimeoutSeconds()))
            .proxy(new ProxySelector() {
                @Override
                public List<Proxy> select(URI uri) {
                    return List.of(Proxy.NO_PROXY);
                }

                @Override
                public void connectFailed(URI uri, SocketAddress sa, IOException e) {
                    // 不走代理，此回调不会触发，无需处理
                }
            })
            .version(HttpClient.Version.HTTP_1_1)
            .build();
    }
}
