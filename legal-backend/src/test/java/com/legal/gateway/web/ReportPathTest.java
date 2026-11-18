package com.legal.gateway.web;

import tools.jackson.databind.ObjectMapper;
import com.legal.gateway.auth.AuthProperties;
import com.legal.gateway.config.LegalProperties;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.nio.file.Path;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

/**
 * 报告文件名的路径穿越防护 —— 本次改动里**唯一的安全面**。
 *
 * <p>文件名来自 URL，是完全不可信的输入。这个测试是它的回归网：
 * 以后谁把 {@code NAME_RE} 放宽、或者把 {@code normalize()} 那步删掉，这里会立刻红。
 *
 * <p>⚠️ 注意测试里用的是**字面量** {@code "..%2F..%2F"}，不是解码后的 {@code "../../"}。
 * 两种都要覆盖，因为它们在 HTTP 栈里走的是不同的路径：
 * 解码后的斜杠会让 Spring 的路由根本匹配不上 {@code /{name}}（返回 404），
 * 而单段的编码形态会**真的进到这个方法里**，只能靠正则挡。
 */
class ReportPathTest {

    private static final Path OUT = Path.of("B:/demo/Legal Consultation/out")
        .toAbsolutePath().normalize();

    private static ReportController controller() {
        // 路径字段是 String（见 LegalProperties 的注释：Spring 绑不定 "../xxx" 到 Path）。
        // 这里传绝对路径的字符串，让 outDirPath() 原样还原。
        LegalProperties props = new LegalProperties(
            "http://127.0.0.1:8000", 660, 5,
            OUT.toString(),
            OUT.resolveSibling("logs/audit.jsonl").toString(),
            OUT.resolveSibling("data/norms").toString(),
            true);
        // 归属口径与这里的路径校验无关 —— 只求构造得出来（该规则自己的回归网
        // 在 ReportOwnershipTest）。闸门关着是最"不怎么筛"的一档。
        AuthProperties auth = new AuthProperties(false, true, Map.of(), java.util.Set.of());
        @SuppressWarnings("unchecked")
        org.springframework.beans.factory.ObjectProvider<com.legal.gateway.auth.DbAuthService> noDb =
            org.mockito.Mockito.mock(org.springframework.beans.factory.ObjectProvider.class);
        org.mockito.Mockito.when(noDb.getIfAvailable()).thenReturn(null);
        ObjectMapper mapper = new ObjectMapper();
        return new ReportController(props, auth, mapper, new ReportMetaStore(props, mapper), noDb);
    }

    @Test
    @DisplayName("合法的报告名解析到 out 目录下")
    void validNameResolves() {
        Path p = controller().resolveReport("20260922-205920.md");
        assertNotNull(p);
        assertEquals(OUT, p.getParent());
    }

    @Test
    @DisplayName("形状对但文件不存在 —— 仍返回路径（404 由调用方判断，不与越界混淆）")
    void wellFormedButMissingStillResolves() {
        Path p = controller().resolveReport("19990101-000000.md");
        assertNotNull(p);
        assertEquals(OUT, p.getParent());
    }

    @Test
    @DisplayName("路径穿越一律拒绝")
    void traversalRejected() {
        ReportController c = controller();
        String[] attacks = {
            "../../logs/audit.jsonl",
            "../audit.jsonl",
            "..%2F..%2Flogs%2Faudit.jsonl",   // 编码形态：会真的进到方法里
            "..%5C..%5Clogs%5Caudit.jsonl",   // 反斜杠形态
            "....//....//logs/audit.jsonl",
            "20260922-205920.md/../../x.md",
            "/etc/passwd",
            "C:\\Windows\\win.ini",
        };
        for (String a : attacks) {
            assertNull(c.resolveReport(a), "不该放过：" + a);
        }
    }

    @Test
    @DisplayName("形状不符的文件名一律拒绝")
    void malformedRejected() {
        ReportController c = controller();
        String[] bad = {
            "abc.md",
            "20260922-205920.md.bak",   // 多后缀
            "2026092-205920.md",        // 日期少一位
            "20260922-20592.md",        // 时间少一位
            "20260922-205920.txt",      // 错扩展名
            "20260922_205920.md",       // 错分隔符
            "20260922-205920.md ",      // 尾随空格
            "bench/qwen25-7b-instruct__cases_civil50-n01.md",  // 子目录
            "",
            "   ",
        };
        for (String b : bad) {
            assertNull(c.resolveReport(b), "不该放过：" + b);
        }
        assertNull(c.resolveReport(null), "空值不该放过");
    }
}
