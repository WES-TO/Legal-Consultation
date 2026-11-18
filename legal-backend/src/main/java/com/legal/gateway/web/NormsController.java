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
 * 前端页面上也写明了这个区别（{@code NormsView.vue} 顶部的提示条）。
 *
 * <p>消费方：前端 {@code legal-frontend/src/views/NormsView.vue}（法条库浏览页）。
 * 在此之前这个接口没有页面用它，是死代码。
 */
@RestController
@RequestMapping("/api/v1/norms")
public class NormsController {

    private static final Logger log = LoggerFactory.getLogger(NormsController.class);

    /** mode → 库文件名。与 Python 侧 mvp/modes.py 的 norms_file 对应 */
    private static final Map<String, String> FILES = Map.of(
        "civil", "articles.jsonl",
        "criminal", "criminal.jsonl",
        "procedure", "procedure_criminal.jsonl"
    );

    private final LegalProperties props;
    private final ObjectMapper mapper;

    public NormsController(LegalProperties props, ObjectMapper mapper) {
        this.props = props;
        this.mapper = mapper;
    }

    /**
     * 一条法条的"可搜索文本"：条号 + 正文 + 法规名 + 简称 + 罪名 + 全部 tags。
     *
     * <p>⚠️ <b>必须带上 tags</b>。tags 里装的正是"用户会说的口语词"
     * （crim_133 的 tags 含「车祸」「撞死人」，而它的正文里**没有这两个词**）。
     * 早先只搜 {@code no + text}，实测在浏览页搜「车祸」返回 0 条 ——
     * 明明库里就有那条规定，只是用户搜的词没出现在正文里。
     * tags 就是为这种情形存在的，不搜它等于废掉了这层设计。
     *
     * <p>注意这仍然是**字面子串匹配**，不是检索：没有分词、没有同义词扩展、
     * 没有加权、没有门槛。真正的检索在 Python 侧的 {@code POST /api/v1/search}。
     */
    private static String haystack(JsonNode n) {
        StringBuilder sb = new StringBuilder()
            .append(n.path("no").asText("")).append(' ')
            .append(n.path("text").asText("")).append(' ')
            .append(n.path("law").asText("")).append(' ')
            .append(n.path("short").asText("")).append(' ')
            .append(n.path("charge").asText(""));
        JsonNode tags = n.path("tags");
        if (tags.isArray()) {
            for (JsonNode t : tags) {
                sb.append(' ').append(t.asText(""));
            }
        }
        return sb.toString().toLowerCase();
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
            log.warn("法条库文件不存在：{}", path.toAbsolutePath());
            return ResponseEntity.status(404).body(Map.of("message", "法条库文件不存在"));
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
            // 详细错误（含绝对路径）只进日志，不回显给客户端
            log.error("读法条库失败 {}", path.toAbsolutePath(), e);
            return ResponseEntity.status(500)
                .body(Map.of("message", "法条库暂时读不出来"));
        }

        if (!q.isBlank()) {
            String needle = q.trim().toLowerCase();
            norms.removeIf(n -> !haystack(n).contains(needle));
        }

        int lim = Math.max(1, Math.min(limit, 200));
        int off = Math.max(0, offset);
        // ★ 越界保护：offset 超过总数时返回空页，而不是让 subList 抛异常变成 500
        List<JsonNode> page = off >= norms.size()
            ? List.of()
            : norms.subList(off, Math.min(norms.size(), off + lim));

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
