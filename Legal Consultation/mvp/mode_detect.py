"""自动判定问题属于民事还是刑事。

**纯规则，不调模型** —— 符合本项目一贯取舍：能确定性解决就不烧算力。
一次模式判定动辄要跑一遍 3B 推理的话，代价比整个检索层都高。

判定分两层：
1. 本模块的关键词加权打分（快、可解释、可测试）；
2. 调用方在两边检索都不确定时，用**检索结果作第二意见** ——
   复用既有的相关性闸门，免费且比关键词更接近"库里到底有没有这个领域"。
   详见 `refine_by_retrieval()`。

⚠️ 混合问题（如"夫妻共同财产包括诈骗所得吗"）必然存在误判。
因此 CLI 必须**把判定结果显式打印出来**，并提供 `--mode` 覆盖 ——
自动判定可以是默认，但不能是黑箱。
"""
from __future__ import annotations

from dataclasses import dataclass

# 强刑事信号：出现基本就锁定刑事，权重高
STRONG_CRIME = (
    "罪", "定罪", "定性", "判刑", "量刑", "判处", "判几年", "会判", "坐牢",
    "有期徒刑", "无期徒刑", "死刑", "拘役", "管制", "缓刑", "假释", "减刑",
    "自首", "立功", "累犯", "共犯", "从犯", "主犯", "教唆",
    "正当防卫", "防卫过当", "紧急避险",
    "刑事责任", "犯罪", "罪名", "构成要件", "追诉", "立案", "逮捕",
    "取保候审", "羁押", "无罪", "有罪", "辩护", "刑法",
)

# 弱刑事信号：罪名与刑事动作词，单独出现不足以定性，但可累积。
# 词表要覆盖真实语序 —— 「他偷了我手机」不含「偷东西」，
# 「我把人打了」不含「打人」，只写规范说法会漏掉最常见的口语表达。
WEAK_CRIME = (
    "盗窃", "偷东西", "小偷", "偷了", "被偷", "偷走",
    "诈骗", "被骗", "骗钱", "骗了", "骗我",
    "抢劫", "抢夺", "抢了", "被抢",
    "杀人", "杀死", "捅死", "打死", "撞死", "致死", "弄死",
    "故意伤害", "打伤", "打了", "被打", "打架", "揍",
    "醉驾", "酒驾", "交通肇事", "肇事", "逃逸", "贪污", "受贿", "行贿",
    "挪用", "职务侵占", "敲诈", "勒索", "贩毒", "毒品", "吸毒", "赌博",
    "寻衅滋事", "聚众斗殴", "洗钱", "拐卖", "强奸", "猥亵", "诽谤",
    "诬告", "非法拘禁", "绑架", "放火", "投毒", "妨害公务", "袭警",
)

# 民事信号
CIVIL = (
    "赔偿", "赔钱", "合同", "违约", "协议", "离婚", "抚养", "抚养权",
    "财产分割", "共同财产", "继承", "遗嘱", "遗产",
    "租赁", "押金", "房租", "房东", "租客", "租房", "买房", "卖房",
    "二手房", "定金", "违约金", "借款", "欠款", "欠条", "借条", "利息",
    "还款", "还钱", "工资", "劳动", "劳动合同", "社保", "辞退", "工伤",
    "经济补偿", "房产", "过户", "相邻", "物业", "业主", "担保", "抵押",
    "侵权", "名誉", "隐私", "个人信息", "离婚协议", "抚养费", "探望权",
    "消费者", "退一赔三", "假货", "质量", "售后", "保险理赔",
    # 知识产权/商事类。这些不属于刑法，但词表里原先没有它们，于是
    # 「商标被抢注怎么办」只能靠弱刑事信号「被抢」判成**刑事** ——
    # 「抢注」含子串「被抢」，是下面 refine_by_retrieval 注释里吐槽过的那个坑。
    # 此前一直靠"两个库都查不到→回落民事"兜底，2026-09-23 刑事门槛从 20 降到 14
    # 后兜底失效（该查询刑事得 14.1，刚好越过），自检立刻变红，这才把它补上。
    # 教训：**兜底不能替代修 bug** —— 兜底被别处的合法改动碰掉时，bug 就露出来了。
    "商标", "抢注", "专利", "著作权", "版权", "股权", "股东",
)

_STRONG_W = 3
_WEAK_W = 1
_CIVIL_W = 2


@dataclass(frozen=True)
class Decision:
    mode: str          # "civil" | "criminal"
    score: int         # 刑事得分 - 民事得分
    reason: str        # 人类可读的判定依据（要打印给用户看）

    def flip(self) -> "Decision":
        other = "civil" if self.mode == "criminal" else "criminal"
        return Decision(other, -self.score, f"检索第二意见改判（原判 {self.mode}）")


def detect(query: str) -> Decision:
    """按关键词加权判定模式。"""
    q = query or ""

    strong = [w for w in STRONG_CRIME if w in q]
    weak = [w for w in WEAK_CRIME if w in q]
    civil = [w for w in CIVIL if w in q]

    c_score = len(strong) * _STRONG_W + len(weak) * _WEAK_W
    v_score = len(civil) * _CIVIL_W
    diff = c_score - v_score

    if diff > 0:
        hits = "、".join((strong + weak)[:4])
        return Decision("criminal", diff,
                        f"刑事信号 {hits}" + (f"（民事信号 {len(civil)} 个）" if civil else ""))
    if diff < 0:
        hits = "、".join(civil[:4])
        return Decision("civil", diff,
                        f"民事信号 {hits}" + (f"（刑事信号 {len(strong + weak)} 个）" if strong or weak else ""))
    # 完全打平：默认民事。刑事是更"重"的判断，不该靠默认值送给用户。
    return Decision("civil", 0, "未检出明显信号，默认按民事处理")


def refine_by_retrieval(decision: Decision, *, civil_ok: bool, criminal_ok: bool) -> Decision:
    """用检索结果作第二意见。

    关键词是字面匹配，遇到「商标被抢注」这类会失手（"被抢注"含"被抢"）；
    而检索闸门衡量的是"这个库里到底有没有对得上的条文"，更接近事实。

    civil_ok / criminal_ok 由调用方用各自的 Retriever 跑一次得到。

    三种情形：
    - 判定的那边查得到     → 维持原判
    - 判定的那边查不到、另一边查得到 → 改判
    - **两边都查不到 → 一律回落民事**。
      刑事是"更重"的判断，两边都没把握时不该把它送给用户；
      回落民事后闸门照样会拒答，用户看到的是"库未覆盖"，
      比一个错误的"刑事"标签诚实得多。
    """
    if not civil_ok and not criminal_ok:
        if decision.mode == "criminal":
            return Decision("civil", 0,
                            f"原判刑事（{decision.reason}），但两个库都未覆盖，回落民事")
        return decision

    if decision.mode == "civil":
        if not civil_ok and criminal_ok:
            return decision.flip()
    else:
        if not criminal_ok and civil_ok:
            return decision.flip()
    return decision
