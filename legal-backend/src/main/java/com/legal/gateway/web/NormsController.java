package com.legal.gateway.web;

import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import com.legal.gateway.config.LegalProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 法条库浏览。和报告一样：**网关直接读文件**，不经过 Python。
 *
 * <p>⚠️ 这是**只读的列表接口**，做的是"按条号/关键词字面筛选"，不是检索 ——
 * 真正的 BM25 检索（带同义词扩展、四层加权、门槛判定）在 Python 侧，
 * 那是 {@code POST /api/v1/search} 的事。别把两者混为一谈。
 *
 * <p>目前前端还没有消费这个接口的页面（见方案文档里的 {@code NormsView.vue}，
 * 尚未实现），是**预留给法条库浏览页**的。
 */
@RestController
@RequestMapping("/api/v1/norms")
public class NormsController {

    private static final Logger log = LoggerFactory.getLogger(NormsController.class);

    /** mode → 库文件名。与 Python 侧 mvp/modes.py 的 norms_file 对应 */
    private static final Map<String, String> FILES = Map.of(
        "civil", "articles.jsonl",
        "criminal", "criminal.jsonl"
    );

    private final LegalProperties props;
    private final ObjectMapper mapper;

    public NormsController(LegalProperties props, ObjectMapper mapper) {
        this.props = props;
        this.mapper = mapper;
    }

    @GetMapping
    public ResponseEntity<Map<String, Object>> list(
            @RequestParam(defaultValue = "civil") String mode,
            @RequestParam(defaultValue = "") String q,
            @RequestParam(defaultValue = "50") int limit,
            @RequestParam(defaultValue = "0") int offset) {

        String file = FILES.get(mode);
        if (file == null) {
            return ResponseEntity.status(400)
                .body(Map.of("message", "未知模式：" + mode + "（可选 civil / criminal）"));
        }

        Path path = props.normsDirPath().resolve(file);
        if (!Files.isRegularFile(path)) {
            return ResponseEntity.status(404)
                .body(Map.of("message", "法条库文件不存在：" + path.toAbsolutePath()));
        }

        List<JsonNode> norms = new ArrayList<>();
        try {
            for (String line : Files.readAllLines(path, StandardCharsets.UTF_8)) {
                if (line.isBlank() || line.startsWith("#")) {
                    continue;   // 库里允许有 # 注释行（见 articles.jsonl 头部）
                }
                try {
                    norms.add(mapper.readTree(line));
                } catch (JacksonException bad) {
                    // 坏行跳过，不让整个库挂掉
                }
            }
        } catch (IOException e) {
            log.error("读法条库失败 {}", path.toAbsolutePath(), e);
            return ResponseEntity.status(500)
                .body(Map.of("message", "法条库读不出来：" + e.getMessage()));
        }

        if (!q.isBlank()) {
            String needle = q.trim().toLowerCase();
            norms.removeIf(n -> !(n.path("no").asText("") + n.path("text").asText(""))
                .toLowerCase().contains(needle));
        }

        int lim = Math.max(1, Math.min(limit, 200));
        int off = Math.max(0, offset);
        List<JsonNode> page = norms.subList(off, Math.min(norms.size(), off + lim));

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("mode", mode);
        out.put("total", norms.size());
        out.put("offset", off);
        out.put("limit", lim);
        out.put("norm_file", path.getFileName().toString());
        out.put("items", page);
        return ResponseEntity.ok(out);
    }
}
