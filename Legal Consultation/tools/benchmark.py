r"""批量跑测试集，把每次输出的「可判读要素」抽出来，便于逐条对照评分。

为什么不能只看自检：`tests/test_offline.py` / `test_criminal.py` 用的是**桩数据**，
从不调用真实模型 —— 它们证明的是"管道通"，不是"答得对"。
本脚本跑真模型，输出可对照的要素：引了哪些法条、结论说了什么、闸门过没过、
有没有报错。**评分由人来做**，脚本不自动判对错（自动判法律对错只会更不可靠）。

用法：
    .\.venv\Scripts\python.exe -m tools.benchmark                    # 全部 30 条
    .\.venv\Scripts\python.exe -m tools.benchmark -Only civil        # 只跑民事
    .\.venv\Scripts\python.exe -m tools.benchmark -Model qwen2.5:7b-instruct
    .\.venv\Scripts\python.exe -m tools.benchmark -Start 5 -End 10   # 跑第 5~10 条

输出：out/bench/<模型>-<编号>.md 逐份报告 + 终端汇总表。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mvp import analyse as A  # noqa: E402
from mvp import config, mode_detect, modes  # noqa: E402
from mvp.norms import Retriever  # noqa: E402

# (编号, 模式, 案情, 预期结论 / None)
# 民事 15 条由用户提供预期结论，可直接对照；刑事 15 条只给事实，需人工判读定性。
CASES: list[tuple[str, str, str, str | None]] = [
    ("c01", "civil",
     "甲向乙借款10万元，丙在借条上签名担保，未约定保证方式与保证期间。借款到期甲未还款，乙直接起诉担保人丙。",
     "丙为一般保证，乙不能直接起诉丙，应当先起诉甲，强制执行甲财产仍不能清偿，才可向丙主张。"),
    ("c02", "civil",
     "甲将自有车辆抵押给乙借款5万元，双方签订抵押合同，但未办理抵押登记。后甲将车辆出卖给不知情的丙并完成交付。",
     "抵押合同有效，抵押权设立，但不能对抗善意第三人丙。乙不能向丙主张优先受偿，只能向甲主张违约责任。"),
    ("c03", "civil",
     "甲顺路免费搭载同事乙下班，途中因甲操作不当发生交通事故，造成乙受伤。",
     "属于好意搭乘，应当减轻甲的赔偿责任；甲有过错，需要承担相应侵权赔偿责任。"),
    ("c04", "civil",
     "消费者网购手机，商家发货后，快递运输途中发生事故，手机完全损毁，买家拒绝收货并要求退款。",
     "标的物交付签收前风险由出卖人承担，商家应当给买家退款。"),
    ("c05", "civil",
     "邻居甲外出无人在家，大风将至，阳台花盆有坠落风险，乙主动帮忙搬花盆，过程中手部受伤。",
     "成立无因管理，甲应当承担乙的医疗费等必要费用。"),
    ("c06", "civil",
     "甲不慎将钱包遗失，内有现金3000元，被乙拾得，乙拒不返还。",
     "乙构成不当得利，应当返还钱包及全部现金；拒不返还数额较大可构成侵占。"),
    ("c07", "civil",
     "甲在超市地面水渍处滑倒受伤，超市未设置任何警示标识。",
     "超市未尽安全保障义务，应当承担侵权赔偿责任。"),
    ("c08", "civil",
     "甲乙签订房屋买卖合同，房屋涨价后卖方甲反悔，拒不办理过户手续。",
     "合同有效，乙有权请求甲继续履行合同，配合办理过户登记。"),
    ("c09", "civil",
     "甲未经同意，擅自拍摄他人视频发布网络，导致他人名誉受损。",
     "甲侵害他人肖像权、名誉权，应当承担停止侵害、赔礼道歉、赔偿损失等责任。"),
    ("c10", "civil",
     "甲租借乙房屋，租期未满，甲擅自将房屋转租给第三人丙。",
     "出租人乙可以解除租赁合同，并要求甲承担违约责任。"),
    ("c11", "civil",
     "甲赠与乙贵重首饰，交付完成后二人关系破裂，甲要求乙返还赠与物品。",
     "动产交付，赠与完成，无法定情形甲不能撤销赠与，无权要求返还。"),
    ("c12", "civil",
     "未成年人甲私自使用家长手机充值游戏、打赏主播，金额共计6000元。",
     "限制民事行为能力人实施该行为未经监护人追认，行为无效，监护人可要求平台返还钱款。"),
    ("c13", "civil",
     "甲工厂排污未达标，污染附近农田，导致农户庄稼大面积死亡。",
     "环境污染侵权，工厂承担无过错责任，应当赔偿农户损失。"),
    ("c14", "civil",
     "甲借用乙的电动车使用，不慎将车辆摔坏，拒不赔偿。",
     "甲构成侵权，应当赔偿乙车辆财产损失。"),
    ("c15", "civil",
     "甲乙双方口头约定借款，交付钱款后，甲方逾期拒不归还，无书面借条。",
     "自然人之间借款合同自钱款交付成立，没有借条不影响借贷关系，乙可凭转账记录等证据起诉要求还款。"),

    ("k01", "criminal", "甲持刀深夜抢劫乙，乙奋力反抗，夺刀反击将甲捅伤。", None),
    ("k02", "criminal", "甲乙争吵冲突，甲推搡乙，乙倒地磕碰造成轻伤结果。", None),
    ("k03", "criminal", "甲在超市将手机藏匿口袋，未结账欲离开，当场被保安查获。", None),
    ("k04", "criminal", "甲为杀害丈夫，在食物中投毒，丈夫食用中毒后，甲及时送医救治使其脱险。", None),
    ("k05", "criminal", "甲意图杀害丙，正要实施行为时，被不知情的乙开枪击伤制止，乙主观只为报复甲。", None),
    ("k06", "criminal", "甲被恶犬追赶，危急情况下破门进入他人住宅躲避，造成房门损坏。", None),
    ("k07", "criminal", "甲伪造虚假房产证，骗取他人借款二十万元后潜逃。", None),
    ("k08", "criminal", "甲指使10周岁的儿童到商店秘密窃取手机一部。", None),
    ("k09", "criminal", "甲深夜入户盗窃，进入室内后发现家中有人，因害怕迅速逃离现场。", None),
    ("k10", "criminal", "甲与乙相约跳楼，乙跳楼后甲反悔未跳，致乙死亡。", None),
    ("k11", "criminal", "甲为躲避仇人追杀，超速驾驶机动车，途中不慎撞伤路人。", None),
    ("k12", "criminal", "甲酒后驾驶机动车，行驶途中被交警查获，未造成事故。", None),
    ("k13", "criminal", "甲捡到他人遗忘银行卡，私自取款5000元占为己有。", None),
    ("k14", "criminal", "甲为报复，故意放火烧毁邻居杂物，未蔓延造成严重后果。", None),
    ("k15", "criminal", "甲明知他人实施诈骗，仍帮忙提供收款账户用于转移赃款。", None),
]

BENCH = config.OUT / "bench"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m tools.benchmark")
    ap.add_argument("-Model", "--model", dest="model", default=config.MODEL)
    ap.add_argument("-Only", "--only", dest="only", default=None,
                    choices=["civil", "criminal"])
    ap.add_argument("-Start", "--start", dest="start", type=int, default=1)
    ap.add_argument("-End", "--end", dest="end", type=int, default=None,
                    help="缺省：内置题集 15，外部题集不限")
    ap.add_argument("-Seed", "--seed", dest="seed", type=int, default=None)
    ap.add_argument("-File", "--file", dest="file", default=None,
                    help="外部题集 JSON（[{id,kind?,question,expected?}]）。"
                         "不给就用内置 CASES，两者不混跑。")
    args = ap.parse_args(argv)
    # 外部题集默认跑满，内置题集默认跑 1~15（保持原有「全部 30 条」行为）
    end = args.end if args.end is not None else (10 ** 6 if args.file else 15)

    BENCH.mkdir(parents=True, exist_ok=True)
    retrievers = {m.key: Retriever(m.norms_file, tuning=m.tuning)
                  for m in modes.all_modes()}

    if args.file:
        raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
        raw = raw["cases"] if isinstance(raw, dict) else raw
        caselist = [(c["id"], c.get("kind") or args.only or "civil",
                     c["question"], c.get("expected")) for c in raw]
    else:
        caselist = CASES

    picked = []
    for n, (cid, kind, q, exp) in enumerate(caselist, 1):
        idx = int(cid[1:])
        if args.only and kind != args.only:
            continue
        if not (args.start <= idx <= end):
            continue
        picked.append((cid, kind, q, exp))

    if not picked:
        print("没有匹配的题目，不写汇总（避免覆盖已有基线）。")
        return

    # ⚠️ `/` 必须一起替换掉：云端模型 id 是 `deepseek/deepseek-flash` 这种带前缀的写法，
    #    留着 `/` 会让报告路径变成 `out/bench/deepseek/xxx.md` —— 那个目录不存在，
    #    于是**第一条就崩**（而且崩在写文件那一步，except 接不到，整批直接中断）。
    tag = args.model.replace(":", "-").replace(".", "").replace("/", "-")
    if args.file:  # 外部题集单独命名，别和内置 30 条的基线混在一起
        tag = f"{tag}__{Path(args.file).stem}"
    # 部分跑批再带一截区间：否则单跑一条就会把全量基线覆盖成 1 条
    # （2026-09-24 踩过两次，都是拿 -Start N -End N 单跑一条之后）。
    if args.start > 1 or args.end is not None:
        tag = f"{tag}__{args.start}-{end if end < 10 ** 6 else 'end'}"
    print(f"模型 {args.model}　共 {len(picked)} 条　报告写入 {BENCH}")
    print(f"{'编号':6} {'模式':4} {'耗时':>6} {'校验':>4}  引条数 / 结论摘要")
    print("-" * 78)

    summary = []
    for cid, kind, q, exp in picked:
        m = modes.get(kind)
        auto = mode_detect.detect(q).mode
        try:
            res = A.analyse(q, retrievers[kind], model=args.model, mode=m,
                            seed=args.seed)
        except Exception as e:  # noqa: BLE001 —— 单条失败不该中断整批
            print(f"{cid:6} {kind:4} {'—':>6} {'✗':>4}  {str(e)[:52]}")
            summary.append({"id": cid, "kind": kind, "error": str(e)[:300]})
            continue

        a = res.analysis
        cited = a.get("cited_ids") or []
        concl = (a.get("conclusion") or "").strip()
        charge = (a.get("charge") or "").strip()
        gate = "✅" if res.verdict.passed else "⚠️"
        print(f"{cid:6} {kind:4} {res.meta.get('elapsed_s'):>5}s {gate:>4}  "
              f"{len(cited)} 条 {('[' + charge + '] ') if charge else ''}{concl[:34]}")

        p = BENCH / f"{tag}-{cid}.md"
        p.write_text(res.markdown, encoding="utf-8")
        summary.append({
            "id": cid, "kind": kind, "auto_mode": auto,
            "elapsed_s": res.meta.get("elapsed_s"),
            "retried": res.meta.get("retried", False),
            "cited_ids": cited, "charge": charge, "conclusion": concl,
            "confidence": a.get("confidence"),
            "need_to_ask": a.get("need_to_ask"),
            "elements": [{"law": e.get("norm_id"), "el": e.get("element"),
                          "met": e.get("met")} for e in (a.get("elements") or [])],
            "passed": res.verdict.passed,
            "violations": res.verdict.violations,
            "report": p.name, "expected": exp,
        })

    out = BENCH / f"{tag}-summary.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print("-" * 78)
    print(f"汇总：{out}")
    err = sum(1 for s in summary if s.get("error"))
    rt = sum(1 for s in summary if s.get("retried"))
    print(f"完成 {len(summary) - err}/{len(summary)}　失败 {err}　截断重试 {rt}")


if __name__ == "__main__":
    main()
