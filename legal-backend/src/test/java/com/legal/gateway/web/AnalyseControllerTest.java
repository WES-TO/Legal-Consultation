package com.legal.gateway.web;

import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.node.ObjectNode;
import com.legal.gateway.auth.PassphraseAuthFilter;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

/**
 * 转发体里的 {@code user} 字段 —— <b>报告隔离里唯一一处防伪的代码</b>。
 *
 * <p>这一条要是错了，前面所有隔离工作都是摆设：归属是报告列表的过滤依据，而请求体
 * 是客户端给的 —— 只要"客户端写的 user 能活下来"，任何人都能把报告挂到别人名下，
 * 或者把别人的报告藏进自己的列表。
 *
 * <p>所以这里测的不是"能不能正确写入"，而是<b>覆盖</b>：客户端写什么都会被丢掉。
 */
class AnalyseControllerTest {

    private static final ObjectMapper MAPPER = new ObjectMapper();

    /** 只用到 withUser —— 两个依赖传 null，路径不对会当场 NPE，比静默通过强。 */
    private static final AnalyseController CONTROLLER =
        new AnalyseController(null, null, MAPPER);

    private static JsonNode body(String json) {
        return MAPPER.readTree(json);
    }

    private static MockHttpServletRequest requestAs(String user) {
        MockHttpServletRequest req = new MockHttpServletRequest();
        if (user != null) {
            req.setAttribute(PassphraseAuthFilter.USER_ATTR, user);
        }
        return req;
    }

    @Test
    @DisplayName("★ 客户端自称的 user 被覆盖 —— 这是隔离成立的前提")
    void clientSuppliedUserIsOverwritten() {
        ObjectNode out = CONTROLLER.withUser(
            body("{\"query\":\"我被辞退了\",\"user\":\"李四\"}"), requestAs("张三"));
        assertEquals("张三", out.get("user").asText());
    }

    @Test
    @DisplayName("闸门关着（身份为 null）—— 客户端写的 user 要被删掉，不能留下")
    void noIdentityStripsUser() {
        ObjectNode out = CONTROLLER.withUser(
            body("{\"query\":\"我被辞退了\",\"user\":\"李四\"}"), requestAs(null));
        assertFalse(out.has("user"), "闸门关着时审计里不该出现归属字段");
    }

    @Test
    @DisplayName("已解出的身份被写进去，其余字段一个不动")
    void otherFieldsUntouched() {
        ObjectNode out = CONTROLLER.withUser(
            body("{\"query\":\"我被辞退了\",\"mode\":\"civil\",\"save_report\":false}"),
            requestAs("张三"));
        assertEquals("张三", out.get("user").asText());
        assertEquals("我被辞退了", out.get("query").asText());
        assertEquals("civil", out.get("mode").asText());
        assertFalse(out.get("save_report").asBoolean());
    }

    @Test
    @DisplayName("请求体不是对象 —— 不炸，交回一个空对象让 Python 去报 422")
    void nonObjectBodyDoesNotThrow() {
        // 网关不替 Python 判断"请求体合不合法"，只保证自己不因为畸形输入而 500。
        ObjectNode out = CONTROLLER.withUser(body("[1,2,3]"), requestAs("张三"));
        assertEquals("张三", out.get("user").asText());
    }
}
