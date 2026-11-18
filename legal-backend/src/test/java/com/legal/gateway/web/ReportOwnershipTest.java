package com.legal.gateway.web;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;
import com.legal.gateway.auth.AuthProperties;
import com.legal.gateway.config.LegalProperties;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

import java.nio.file.Path;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * 报告归属的回归网 —— 本次改动里**唯一一处决定"看不看得见别人的东西"**的地方。
 *
 * <p>为什么值得单独一张表：这条规则的三种输入（闸门口径 / 记录有没有 user /
 * 当前身份是谁）组合起来有 8 种情况，而其中至少三种是"看起来对、实际会漏"的：
 * 闸门关掉后列表突然变空、旧记录被连自己都看不见、以及最糟的那条 ——
 * <b>客户端自称身份</b>（由 {@code AnalyseController.withUser} 的覆盖语义挡住，
 * 见 {@link AnalyseControllerTest}）。
 *
 * <p>注意这张表<b>故意不测 404 与 403 的区别</b>：那是 {@code detail()} 的响应码，
 * 判据本身是这里的 {@code visible()}。两者混在一个测试里，以后改判据时会不知道该改哪边。
 */
class ReportOwnershipTest {

    private static final ObjectMapper MAPPER = new ObjectMapper();

    private static ReportController controller(boolean authEnabled, boolean shareLegacy) {
        Path out = Path.of("B:/demo/Legal Consultation/out").toAbsolutePath().normalize();
        LegalProperties props = new LegalProperties(
            "http://127.0.0.1:8000", 660, 5,
            out.toString(),
            out.resolveSibling("logs/audit.jsonl").toString(),
            out.resolveSibling("data/norms").toString(),
            true);
        @SuppressWarnings("unchecked")
        org.springframework.beans.factory.ObjectProvider<com.legal.gateway.auth.DbAuthService> noDb =
            org.mockito.Mockito.mock(org.springframework.beans.factory.ObjectProvider.class);
        org.mockito.Mockito.when(noDb.getIfAvailable()).thenReturn(null);
        return new ReportController(props,
            new AuthProperties(authEnabled, shareLegacy, Map.of(), java.util.Set.of()),
            MAPPER, new ReportMetaStore(props, MAPPER), noDb);
    }

    /** 造一条审计记录。user 传 null 表示"这条记录**根本没有** user 字段"。 */
    private static JsonNode rec(String user) {
        ObjectNode n = MAPPER.createObjectNode();
        n.put("report", "20261008-120000.md");
        n.put("query", "示例问题");
        if (user != null) {
            n.put("user", user);
        }
        return n;
    }

    @Test
    @DisplayName("闸门关着 —— 一律可见（必须真的回到改造前的形态，否则「改 false」这个开关是骗人的）")
    void gateOffShowsEverything() {
        ReportController c = controller(false, true);
        assertTrue(c.visible(rec("张三"), null), "别人的报告也该可见");
        assertTrue(c.visible(rec(null), null), "旧记录可见");
        // ⚠️ 连 share-legacy-reports: false 都得放行：闸门关着时这个开关没有意义，
        //    让它们互相影响只会产生"关掉鉴权反而看不见旧报告"这种无法解释的行为。
        assertTrue(controller(false, false).visible(rec(null), null));
    }

    @Test
    @DisplayName("闸门开着 —— 自己的报告可见，别人的不可见")
    void ownReportsVisible() {
        ReportController c = controller(true, true);
        assertTrue(c.visible(rec("张三"), "张三"));
        assertFalse(c.visible(rec("李四"), "张三"));
    }

    @Test
    @DisplayName("旧记录（没有 user 字段）跟随 share-legacy-reports 开关")
    void legacyFollowsFlag() {
        assertTrue(controller(true, true).visible(rec(null), "张三"), "默认口径：保持改造前的可见性");
        assertFalse(controller(true, false).visible(rec(null), "张三"), "关掉后谁都不显示（含自己）");
    }

    @Test
    @DisplayName("user 是空串 / 空白 —— 当作无归属，不能变成一个「谁都对不上」的名字")
    void blankUserIsLegacy() {
        assertTrue(controller(true, true).visible(rec(""), "张三"));
        assertTrue(controller(true, true).visible(rec("   "), "张三"));
        assertFalse(controller(true, false).visible(rec(""), "张三"));
    }

    @Test
    @DisplayName("闸门开着却拿不到身份 —— fail-closed，宁可看不见")
    void missingIdentityFailsClosed() {
        // 正常到不了这里（PassphraseAuthFilter 会先 401）。但万一以后有人把
        // /api/v1/reports 加进白名单，这里必须挡住，而不是变成"白名单路径下报告全开"。
        assertFalse(controller(true, true).visible(rec(null), null),
            "这个时候 share-legacy-reports: true 不该救场");
        assertFalse(controller(true, true).visible(rec("张三"), null));
    }
}
