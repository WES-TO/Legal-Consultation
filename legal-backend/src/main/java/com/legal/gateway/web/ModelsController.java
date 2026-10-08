package com.legal.gateway.web;

import com.legal.gateway.proxy.AnalysisProxy;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * 模型目录（前端模型下拉的数据源）。**纯转发给 Python**，网关不自己算。
 *
 * <p>★ 为什么不放在网关侧算：目录的真相分散在两个**只有 Python 够得着**的地方 ——
 * Ollama 的 {@code /api/tags}（这台机器实际装了哪些模型）和 Python 进程的环境变量
 * （服务端有没有配云端 key）。网关自己维护一份的话必然与这两处漂移，
 * 而漂移的表现是"下拉里选了一个跑不了的模型"，用户只会觉得"点了没反应"。
 *
 * <p>它和 {@code /api/v1/health} 的区别：health 是"服务活着吗"，
 * models 是"有哪些模型能选"。前者免鉴权（没登录时就该能判断故障在哪一层），
 * 后者**不免** —— 它列的是这台机器的能力和后端配置，不登进来不该看到。
 */
@RestController
@RequestMapping("/api/v1")
public class ModelsController {

    private final AnalysisProxy proxy;

    public ModelsController(AnalysisProxy proxy) {
        this.proxy = proxy;
    }

    /** 与 {@code /api/v1/search} 一样是直通；状态码原样透传，别在这里包装。 */
    @GetMapping("/models")
    public ResponseEntity<byte[]> models() throws Exception {
        return proxy.proxyGet("/api/v1/models");
    }
}
