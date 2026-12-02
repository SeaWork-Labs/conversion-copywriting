#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""罗斯蒙德转化文案 · 成稿体检脚本。

对一份已成稿的营销文案做**确定性**检查：是否缺 CTA、是否行话堆砌、是否通篇自我视角、
是否有具体数字支撑、句子是否过长等。输出可操作的修改建议，并给出百分制评分。

设计原则：
- 只做"能写死的规则"，主观质量判断交给模型。
- 零第三方依赖，纯 Python 标准库。
- 检查的是文本，不联网、不写文件、不读取入参之外的任何路径。

退出码：
  0  通过（无 ERROR 级问题）
  1  存在 ERROR 级问题，按建议修
  2  入参不合法或文件不可读（调用方立刻就能修）
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

MAX_FILE_BYTES = 512 * 1024

EXIT_OK = 0
EXIT_ISSUE = 1
EXIT_USAGE = 2


class UsageError(Exception):
    """入参不合法或输入不可读。"""


# ---------------------------------------------------------------- 词库

# 行话/黑话 -> 修改建议。命中即扣分，因为它替代了具体信息。
JARGON = {
    # 中文互联网黑话
    "赋能": "删掉，改写具体动作：把什么环节的时间/成本从 X 降到 Y",
    "抓手": "删掉，直接说要做的那个动作",
    "闭环": "说清是哪两个环节被打通，中间省掉了什么",
    "沉淀": "说清沉淀下来的是什么、现在能用它干什么",
    "打法": "换成具体做法的描述",
    "颗粒度": "说清粗到什么程度、细到什么程度",
    "对齐": "说清和谁对齐、对齐后谁不用再返工",
    "心智": "换成用户实际会做的那个决定",
    "拉通": "说清打通了哪几方、少开了几次会",
    "组合拳": "列出具体是哪几件事",
    "生态化反": "换成可验证的结果描述",
    "行业领先的一站式": "换成可核验的事实：客户数、年限、覆盖范围",
    "深度融合": "说清融合后多了什么能力",
    "多维度": "列出具体是哪几个维度",
    "全方位": "列出具体覆盖了哪几项",
    "极致体验": "换成用户能感知的具体细节",
    # 英语商务腔
    "leverage": "换成 use / cut / speed up 等具体动词",
    "synergy": "说清合并后具体多出什么",
    "paradigm": "换成具体的做法或变化",
    "best-in-class": "换成可核验的排名、客户数或年限",
    "cutting-edge": "换成具体技术点与它带来的结果",
    "game-changer": "说清具体改变了哪个环节",
    "seamlessly": "说清中间不需要人做什么",
    "robust": "换成具体的可靠性数据，如可用性 99.9%",
    "world-class": "换成可核验的事实",
    "move the needle": "说清拉动的是哪个指标、多少幅度",
    "circle back": "换成具体时间与动作",
    "low-hanging fruit": "列出具体是哪几项",
}

# 空洞宣称（无数字佐证的形容词/程度词）
VAGUE_CLAIM = [
    "大幅提升", "显著提高", "极大程度", "质的飞跃", "突飞猛进",
    "快速上手", "简单易用", "轻松搞定", "一步到位", "省心省力",
    "significantly", "dramatically", "massively", "very fast", "super easy",
    "instantly", "effortlessly", "10x",
]

# CTA 识别：命令式动词 + 用户可得物
CTA_PATTERNS = [
    r"立即[领下预约申请体验购买]", r"马上[领下预约申请]",
    r"[领抢]取", r"免费[试用体验领申请注册下载预约]",
    r"[预]约[一]?[个]?(演示|咨询|通话|诊断|试用|名额)",
    r"[下]载", r"[在]?线[咨]询", r"[开]始[使用体验创建]",
    r"[加]入", r"[报]名", r"[订]阅", r"[获]取", r"[查]看报价",
    r"[购]买", r"[立]刻", r"[今]天就",
    r"\bstart (my|your|the)\b", r"\bget (the|your|my)\b",
    r"\bbook (my|your|a)\b", r"\bclaim (your|my)\b",
    r"\btry (it|now|for free)\b", r"\bdownload the\b",
    r"\bsign up\b", r"\bbuy now\b", r"\badd to cart\b",
    r"\bschedule (a|my|your)\b", r"\bsee pricing\b",
]

# 自我视角 / 功能陈述标记（feature）
FEATURE_MARKERS = [
    r"我们(的)?(产品|平台|系统|方案|工具|服务)", r"本公司", r"我方", r"我们提供", r"我们支持",
    r"我们采用", r"我们拥有", r"具备", r"覆盖全", r"内置", r"集成", r"自主研发",
    r"\bwe (offer|provide|deliver|build|have)\b", r"\bour (product|platform|tool|solution)\b",
    r"\bfeature[sd]?\b", r"\bintegrat", r"\bpowered by\b", r"\bbuilt (with|on)\b",
]

# 用户视角 / 收益标记（benefit）
BENEFIT_MARKERS = [
    r"你(将|会|可以|无需|不再|能|从此)", r"您(将|会|可以|无需|不再|能)", r"省(下|掉|去)",
    r"少(花|走|用|加班|返工)", r"不用再", r"从此告别", r"再也不用", r"每天多出",
    r"\byou (save|cut|get|skip|gain|stop|avoid)\b", r"\bno more\b", r"\bnever (again )?\b",
    r"\bso you can\b", r"\bwithout\b", r"\binstead of\b", r"\bsave \d", r"\bcut \d",
]

# 第二人称
YOU_TOKENS = [r"你", r"您", r"你们", r"\byou\b", r"\byour\b", r"\byours\b"]
# 第一人称
WE_TOKENS = [r"我们", r"我方", r"本公司", r"敝司", r"\bwe\b", r"\bour\b", r"\bus\b", r"\bI\b"]

CJK = re.compile(r"[\u4e00-\u9fff]")
SENT_SPLIT = re.compile(r"[^。！？；…!?;\n]+[。！？；…!?;\n]?")


# ---------------------------------------------------------------- 工具

def read_source(args):
    if args.file:
        path = args.file
        if not os.path.isfile(path):
            raise UsageError("文件不存在或不是普通文件：%s" % path)
        size = os.path.getsize(path)
        if size == 0:
            raise UsageError("文件为空：%s" % path)
        if size > MAX_FILE_BYTES:
            raise UsageError("文件超过 %d KB 上限（实际 %d 字节），请只提交文案正文"
                             % (MAX_FILE_BYTES // 1024, size))
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except UnicodeDecodeError:
            raise UsageError("文件不是 UTF-8 编码，请转码后重试：%s" % path)
        except OSError as exc:
            raise UsageError("文件读取失败：%s" % exc)
        return path, text
    if hasattr(sys.stdin, "buffer"):
        raw = sys.stdin.buffer.read()
    else:                                     # pragma: no cover
        raw = sys.stdin.read().encode("utf-8")
    if not raw.strip():
        raise UsageError("标准输入为空，没有可检的内容")
    text = raw.decode("utf-8", errors="replace")
    return "<stdin>", text


def detect_lang(text):
    return "中文" if len(CJK.findall(text)) >= 20 else "英文"


def count_matches(text, patterns):
    hits = []
    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            hits.append(m.group(0))
    return hits


TERMINAL = r"[。！？；…!?:：]$"
LIST_HEAD = re.compile(r"^(#{1,6}\s|[-*+]\s|>\s|\d+[.、)]\s|\|)")


def dewrap(text):
    """还原被硬换行切断的句子。

    真实稿件常为排版手动折行，若不还原，句子长度统计会被低估。
    只在"上一行不以句末标点收尾、且本行不是列表/标题/表格行"时才向上合并。
    """
    out = []
    for ln in text.split("\n"):
        s = ln.strip()
        prev_terminal = bool(out) and bool(re.search(TERMINAL, out[-1].rstrip()))
        if out and s and not prev_terminal and not LIST_HEAD.match(s):
            out[-1] = out[-1] + s
        else:
            out.append(ln)
    return "\n".join(out)


def sentences(text, lang):
    out = []
    for seg in SENT_SPLIT.findall(dewrap(text)):
        seg = seg.strip()
        if not seg:
            continue
        n = len(CJK.findall(seg)) if lang == "中文" else len(seg.split())
        out.append((seg, n))
    return out


def snippet(seg, limit=42):
    seg = " ".join(seg.split())
    return seg if len(seg) <= limit else seg[:limit] + "…"


def grade(score):
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    return "D"


# ---------------------------------------------------------------- 规则

def run_checks(text, lang):
    """返回 (issues, stats)。issues 元素为 dict。"""
    issues = []
    flat = " ".join(text.split())

    def add(level, rid, title, evidence, advice):
        issues.append({"level": level, "rule": rid, "title": title,
                       "evidence": evidence, "advice": advice})

    # 基本统计
    chars = len(CJK.findall(text)) if lang == "中文" else len(flat.split())
    sents = sentences(text, lang)
    n_sents = len(sents)

    # ---- R1 标题 ----
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    has_heading = bool(lines) and (lines[0].startswith("#") or
                                   len(CJK.findall(lines[0])) <= 40 or
                                   len(lines[0].split()) <= 14)
    if not lines:
        add("ERROR", "R1", "内容为空", ["没有任何正文"], "先把文案写出来再体检")

    # ---- R2 CTA ----
    cta_hits = list({h.lower() for h in count_matches(flat, CTA_PATTERNS)})
    if lines and not cta_hits:
        add("ERROR", "R2", "缺少号召性用语（CTA）",
            ["全文未匹配到任何 CTA 措辞"],
            "补一句 [动作动词]+[用户得到什么]+[降低阻力]，如「领取免费模板」「预约 15 分钟诊断」")
    elif len(cta_hits) > 3:
        add("WARN", "R2", "CTA 过多，注意力被分散",
            ["命中 %d 种 CTA 措辞：%s" % (len(cta_hits), "、".join(list(cta_hits)[:6]))],
            "一个页面只留一个主 CTA，其余降级为次要动作或直接删掉")

    # ---- R3 行话/黑话 ----
    jargon_hits = [(w, JARGON[w]) for w in JARGON if w in text.lower() or w in text]
    if jargon_hits:
        add("WARN", "R3", "存在行话/空洞词",
            ["「%s」" % w for w, _ in jargon_hits[:5]],
            "；".join(sorted({a for _, a in jargon_hits})[:2]))

    # ---- R4 空洞宣称无数字 ----
    vague = sorted({w for w in VAGUE_CLAIM if w in text.lower() or w in text})
    has_number = bool(re.search(r"\d", text))
    if vague and not has_number:
        add("WARN", "R4", "用了程度词但全文没有数字支撑",
            ["词：%s" % "、".join(vague[:5]), "全文未出现任何阿拉伯数字"],
            "把其中至少一条改成可核验数字，如「平均每周省 8 小时」「30 天退款」")

    # ---- R5 视角比 ----
    you_n = len(count_matches(text, YOU_TOKENS))
    we_n = len(count_matches(text, WE_TOKENS))
    if you_n == 0 and lines:
        add("ERROR", "R5", "全文没出现过「你」", ["未命中任何第二人称代词"],
            "文案在自说自话。把主语换成用户的处境，用「你正在…」「你不用再…」开头")
    elif you_n < we_n and we_n > 0:
        add("WARN", "R5", "自我视角压过用户视角",
            ["你/您 出现 %d 次，我们/我方 出现 %d 次" % (you_n, we_n)],
            "把「我们提供 X」改成「你不必再 Y」，让「你」的出现次数超过「我们」")

    # ---- R6 长句 ----
    threshold = 45 if lang == "中文" else 25
    long_sents = [(s, n) for s, n in sents if n > threshold]
    if n_sents >= 3 and len(long_sents) / float(n_sents) > 0.3:
        add("WARN", "R6", "长句占比过高",
            ["%d/%d 句超过 %d %s，例如：%s"
             % (len(long_sents), n_sents, threshold,
                "字" if lang == "中文" else "词", snippet(long_sents[0][0]))],
            "拆句：一句只讲一件事，把从句改成独立短句")

    # ---- R7 具体性 ----
    if lines and not has_number:
        add("WARN", "R7", "全文没有任何数字",
            ["未出现 0-9"],
            "补至少一个具体数字（时间、金额、比例、客户数），可信度立刻提升")

    # ---- R8 功能 vs 收益 ----
    feat = count_matches(text, FEATURE_MARKERS)
    bene = count_matches(text, BENEFIT_MARKERS)
    if feat and len(feat) > len(bene) * 2:
        add("WARN", "R8", "功能陈述多过用户收益",
            ["功能类措辞 %d 处，收益类措辞 %d 处" % (len(feat), len(bene))],
            "每条「我们有什么」后面跟一句「所以你可以不做什么 / 少花多少」")

    # ---- R9 结构分节 ----
    heads = [ln for ln in lines if ln.startswith("#")]
    body_lines = [ln for ln in lines if not ln.startswith("#")]
    if len(body_lines) >= 8 and not heads:
        add("INFO", "R9", "正文较长但没有小标题",
            ["共 %d 个正文段落且无标题行" % len(body_lines)],
            "加 3-5 个小标题，让读者能扫读而不是逐字读")

    # ---- R10 可信证据 ----
    has_quote = bool(re.search(r"[「\"'“”].{6,}[」\"'“”]", text))
    proof_signals = sum([has_number, has_quote,
                         bool(re.search(r"(客户|用户|团队|公司|案例|case|client|customer)", text))])
    if lines and proof_signals <= 1:
        add("INFO", "R10", "缺乏可信证据",
            ["数字=%s，引语=%s，客户/案例提及=%s"
             % (has_number, has_quote, bool(re.search(
                 r"(客户|用户|团队|公司|案例|case|client|customer)", text)))],
            "补上客户原话（带姓名职务）、案例结果数据或第三方背书")

    stats = {
        "lang": lang,
        "chars": chars,
        "sentences": n_sents,
        "long_sentences": len(long_sents),
        "paragraphs": len(lines),
        "you": you_n,
        "we": we_n,
        "cta_variants": len(cta_hits),
        "jargon": len(jargon_hits),
    }
    return issues, stats


def score_of(issues):
    score = 100
    for it in issues:
        if it["level"] == "ERROR":
            score -= 20
        elif it["level"] == "WARN":
            score -= 8
        else:
            score -= 3
    return max(0, score)


# ---------------------------------------------------------------- 输出

def render_text(path, issues, stats, score, limit):
    out = []
    out.append("罗斯蒙德转化文案 · 成稿体检")
    out.append("─" * 52)
    out.append("来源: %s" % path)
    out.append("语言: %s    篇幅: %d %s    句子: %d 句（长句 %d）"
               % (stats["lang"], stats["chars"], "字" if stats["lang"] == "中文" else "词",
                  stats["sentences"], stats["long_sentences"]))
    out.append("视角: 你 %d 次 / 我们 %d 次    CTA 措辞 %d 种    行话 %d 处"
               % (stats["you"], stats["we"], stats["cta_variants"], stats["jargon"]))
    out.append("─" * 52)

    if not issues:
        out.append("[OK] 未检出 ERROR / WARN 级问题。")
    else:
        order = {"ERROR": 0, "WARN": 1, "INFO": 2}
        shown = sorted(issues, key=lambda x: (order[x["level"]], x["rule"]))[:limit]
        for it in shown:
            out.append("[%-5s] %s %s" % (it["level"], it["rule"], it["title"]))
            for ev in it["evidence"]:
                out.append("          · %s" % ev)
            out.append("          → %s" % it["advice"])
        hidden = len(issues) - len(shown)
        if hidden > 0:
            out.append("（另有 %d 条同类问题未展示，加 --limit 0 查看全部）" % hidden)

    counts = {"ERROR": 0, "WARN": 0, "INFO": 0}
    for it in issues:
        counts[it["level"]] += 1
    out.append("─" * 52)
    out.append("得分: %d / 100   等级: %s   (ERROR %d / WARN %d / INFO %d)"
               % (score, grade(score), counts["ERROR"], counts["WARN"], counts["INFO"]))
    if counts["ERROR"]:
        out.append("结论: 不建议发布，先处理 ERROR 项。")
    elif counts["WARN"]:
        out.append("结论: 可发布，但建议先按 WARN 项打磨。")
    else:
        out.append("结论: 通过。")
    return "\n".join(out)


def build_parser():
    p = argparse.ArgumentParser(
        prog="copy_lint.py",
        description="对已成稿的营销文案做确定性体检，输出可操作建议与百分制评分。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="示例:\n"
               "  python3 scripts/copy_lint.py draft.md\n"
               "  cat draft.md | python3 scripts/copy_lint.py --stdin --format json\n")
    p.add_argument("file", nargs="?", help="文案文件路径（UTF-8）")
    p.add_argument("--stdin", action="store_true", help="从标准输入读取文案")
    p.add_argument("--format", choices=["text", "json"], default="text", help="输出格式，默认 text")
    p.add_argument("--limit", type=int, default=12,
                   help="text 格式最多展示几条问题，0 表示不限，默认 12")
    p.add_argument("--strict", action="store_true",
                   help="存在 WARN 也返回退出码 1，用于上线前卡口")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if not args.file and not args.stdin:
            raise UsageError("必须指定文案文件路径，或加 --stdin 从标准输入读取")
        if args.file and args.stdin:
            raise UsageError("--stdin 与文件路径不能同时给出")
        if args.limit < 0:
            raise UsageError("--limit 不能为负数")

        path, text = read_source(args)
        lang = detect_lang(text)
        issues, stats = run_checks(text, lang)
        score = score_of(issues)

        if args.format == "json":
            payload = {
                "source": path,
                "stats": stats,
                "score": score,
                "grade": grade(score),
                "counts": {
                    lvl: sum(1 for i in issues if i["level"] == lvl)
                    for lvl in ("ERROR", "WARN", "INFO")
                },
                "issues": issues,
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(render_text(path, issues, stats, score, args.limit or None))

        counts = {lvl: sum(1 for i in issues if i["level"] == lvl)
                  for lvl in ("ERROR", "WARN", "INFO")}
        if counts["ERROR"]:
            return EXIT_ISSUE
        if args.strict and counts["WARN"]:
            return EXIT_ISSUE
        return EXIT_OK
    except UsageError as exc:
        sys.stderr.write("[x] %s\n" % exc)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
