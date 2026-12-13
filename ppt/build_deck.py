"""三页 deck：P1 八步演化 + 五模块说明 · P2 三步判图 · P3 试验日志。"""

import os

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

INK = RGBColor(0x1F, 0x2A, 0x37)
GREY = RGBColor(0x6B, 0x77, 0x85)
ACCENT = RGBColor(0xD9, 0x62, 0x2B)
DEEP = RGBColor(0x1B, 0x4B, 0x6B)
GREEN = RGBColor(0x2F, 0x7D, 0x4F)
BAND = RGBColor(0xF2, 0xF5, 0xF8)
ZEBRA = RGBColor(0xFA, 0xFB, 0xFC)
RED = RGBColor(0xC0, 0x39, 0x2B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
LINE = RGBColor(0xD8, 0xDE, 0xE6)

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------- P1（用户已确认文案，勿改） ----------
TITLE = "视觉模块设计演化"
SUBTITLE = " 普适流程 : 官方文档 -> 真实照片 ->用户核对，避免AI主动优化产生错觉"
INVARIANTS = "核心　图像坐标+深度相机　·　不确定时返回unknown,降低风险　·　不讨论坐标,讨论个体"
HANDOVER_PRE = "5 个独立模块 "
HANDOVER_BRACE = "{ 认卡 · 看空位 · 看货架 · 看手 · 拦危险 }"
HANDOVER_POST = (" + 5 份 JSON 契约 + 一键自测：对方只传图片路径进来，"
                 "我们只回 JSON、只建议冻结，不直接干扰指令。")
STEPS = [
    ("①", "动态选位"), ("②", "优化判定"), ("③", "场景配置"), ("④", "Ubuntu 适配"),
    ("⑤", "加装 guard"), ("⑥", "接口对齐"), ("⑦", "PhysBrain 互补"), ("⑧", "真机调优"),
]
MODULES = [
    ("认卡", "指尖指向哪张菜单卡"),
    ("看空位", "三个放物区哪格还空着"),
    ("看货架", "下层架子哪格有货"),
    ("看手", "画面里有没有手、在哪"),
    ("拦危险", "手伸进要过的区域就冻结"),
]

# ---------- P2 三步判图 ----------
S_TITLE = "它是怎么判的：一张图走三步"
S_SUB = "不看颜色、不看形状，只看「点落在哪」；行情给结论，给不出就说不知道"
STEPS3 = [
    ("①  原图", "手机拍的画面就是全部输入\n不需要标定板，也不需要机器人联网"),
    ("②  找出 21 个关键点", "模型先找手掌、再逐节数手指\n每个点是一个 x,y 坐标（第 8 号＝食指尖）"),
    ("③  只看食指尖，落在哪张卡", "框内 → 判这张；框外 → 找最近的卡\n认不出 / 手不完整 → 回答「不知道」"),
]
DEMO = "现场演示：① 先拍一张空桌（定三张卡的位置）　② 让人指着卡片再拍一张　③ 一条命令出右侧这张图，全程约 30 秒"

# ---------- P3 试验日志（人话版） ----------
LOG_TITLE = "试验日志：24 张实拍，10 次改规则"
LOG_SUB = "13 组测试 · 24 张真实照片 · 31 项自动检查；每一条失败都换来一条更硬的规则"
ROWS = [
    ("自造图片测规则", "FAIL", "该报警的时候从不报警",
     "算式写错了：手正指在卡上时永远判成「不像」→ 改成比两张卡中心谁更近"),
    ("24 张实拍：靠「手指挡住哪张」判断", "FAIL", "24 张里 22 张都判成雪碧",
     "人指边上两张时，手指根本没盖住卡片 → 改成看「指尖落在哪张卡上」"),
    ("靠「画面哪里变了」找手", "FAIL", "三种算法给出三个不同答案",
     "外套和手指同色同方向，靠颜色形状分不出手 → 换成手部关键点"),
    ("手部检测的严格程度", "WARN", "要求太严时，有一张完全不认手",
     "那张手腕在画面外，只露半只手 → 放宽门槛，能认半只手"),
    ("逐点核对某一张", "WARN", "结论对，但指尖标错了约 120 像素",
     "模型把手指中段当成了指尖 → 给结论加「可信度」标记，不再默认正确"),
    ("人工核对真值", "FAIL", "判成雪碧，人眼看是芬达",
     "指尖其实落在芬达上，但它离雪碧中心更近 → 先看「落在哪张卡的框里」"),
    ("判断「卡被遮住多少」", "FAIL", "总偏向最小的那张卡",
     "三张卡大小不同，用比例不公平 → 改用被遮住的像素面积"),
    ("相邻两张卡被当成一张", "FAIL", "雪碧和芬达被认成同一张",
     "商标白字把卡片切碎，碎块合并得太宽 → 收紧合并范围"),
    ("自动找三张卡的位置", "FAIL", "把背景里的杂志当成了一张卡",
     "杂志面积和卡片差不多大 → 加两条：必须整个在画面内、且在同一水平线上"),
    ("人举着手机拍，画面会晃", "FAIL", "同一张卡算出的距离虚高 156 像素",
     "拿开机那张图的卡位置去比对 → 每一帧重新找卡"),
]
LOG_SUMMARY = ("汇总　13 组测试｜24 张实拍：23 张判对、1 张人没拍全（程序正确拒答，没瞎猜）"
               "｜31 项自动检查全过｜换到 Ubuntu 重跑，逐张一致")


def textbox(slide, x, y, w, h, lines, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = 0
    tf.margin_top = tf.margin_bottom = 0
    for i, spec in enumerate(lines):
        runs = spec[0] if isinstance(spec[0], list) else [(spec[0], spec[1], spec[2], spec[3])]
        space = spec[-1] if isinstance(spec[-1], (int, float)) else 0
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(space)
        for text, size, bold, color in runs:
            r = p.add_run()
            r.text = text
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.color.rgb = color
            r.font.name = "Microsoft YaHei"
    return box


def blank(prs):
    s = prs.slides.add_slide(prs.slide_layouts[6])
    bg = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height)
    bg.fill.solid(); bg.fill.fore_color.rgb = WHITE
    bg.line.fill.background(); bg.shadow.inherit = False
    return s


def header(slide, title, subtitle, accent):
    textbox(slide, 0.70, 0.38, 11.9, 0.66, [(title, 27, True, INK, 0)])
    textbox(slide, 0.70, 1.00, 11.9, 0.38, [(subtitle, 11.5, False, GREY, 0)])
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.42), Inches(0.42),
                                 Inches(0.10), Inches(0.60))
    bar.fill.solid(); bar.fill.fore_color.rgb = accent
    bar.line.fill.background(); bar.shadow.inherit = False


def chevron(slide, x, y, w, h, left=False, color=ACCENT):
    sh = slide.shapes.add_shape(MSO_SHAPE.CHEVRON, Inches(x), Inches(y), Inches(w), Inches(h))
    sh.fill.solid(); sh.fill.fore_color.rgb = color
    sh.line.fill.background(); sh.shadow.inherit = False
    if left:
        sh.rotation = 180
    return sh


def _text_width(text, size):
    """粗估文本宽度（英寸）：中文按 1em、西文按 0.56em。"""
    em = size / 72.0
    units = sum(1.0 if ord(ch) > 0x2E80 else 0.56 for ch in text)
    return units * em


def add_links(slide, x, y, w, items, size=10.5):
    """一行可点击的程序名。

    注意：直接给 run 设 hyperlink，PowerPoint 会用主题里的“超链接蓝”覆盖字体颜色，
    所以这里改成把超链接挂在**文本框**上（click_action），文字颜色就能保持我们自己的配色。
    """
    cx = x
    for i, (label, fname, target) in enumerate(items):
        if i:
            sep = slide.shapes.add_textbox(Inches(cx), Inches(y), Inches(0.3), Inches(0.34))
            stf = sep.text_frame
            stf.margin_left = stf.margin_right = 0
            stf.margin_top = stf.margin_bottom = 0
            sp = stf.paragraphs[0]
            sr = sp.add_run(); sr.text = "·"
            sr.font.size = Pt(size); sr.font.color.rgb = LINE
            sr.font.name = "Microsoft YaHei"
            cx += 0.34

        text = label + " " + fname
        box = slide.shapes.add_textbox(Inches(cx), Inches(y),
                                       Inches(_text_width(text, size) + 0.12), Inches(0.34))
        tf = box.text_frame
        tf.word_wrap = False
        tf.margin_left = tf.margin_right = 0
        tf.margin_top = tf.margin_bottom = 0
        p = tf.paragraphs[0]
        r1 = p.add_run(); r1.text = label + " "
        r1.font.size = Pt(size); r1.font.color.rgb = GREY
        r1.font.name = "Microsoft YaHei"
        r2 = p.add_run(); r2.text = fname
        r2.font.size = Pt(size); r2.font.bold = True
        r2.font.underline = True; r2.font.color.rgb = DEEP
        r2.font.name = "Microsoft YaHei"
        box.click_action.hyperlink.address = target      # 整块可点，避免蓝色覆盖
        cx += _text_width(text, size) + 0.42
    return cx


COVER_SRC = os.path.join(HERE, "source", "封面_排版完成.pptx")


def _copy_slide(src_prs, src_idx, dst_prs):
    """把源演示文稿的一页整页复制过来（保留图片、字体、颜色）。"""
    import copy

    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.oxml.ns import qn

    src = src_prs.slides[src_idx]
    dst = dst_prs.slides.add_slide(dst_prs.slide_layouts[6])
    spTree = dst.shapes._spTree
    for shp in list(dst.shapes):                       # 清掉版式自带的占位符
        shp._element.getparent().remove(shp._element)

    # 背景：先铺一张白底（本套 deck 每页都有），再贴内容
    bg = dst.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, dst_prs.slide_width, dst_prs.slide_height)
    bg.fill.solid(); bg.fill.fore_color.rgb = WHITE
    bg.line.fill.background(); bg.shadow.inherit = False

    for shape in src.shapes:
        el = copy.deepcopy(shape._element)
        spTree.insert_element_before(el, "p:extLst")
        for blip in el.iter(qn("a:blip")):             # 图片要重新挂关系（rId 会变）
            rid = blip.get(qn("r:embed"))
            if not rid:
                continue
            part = src.part.related_part(rid)
            blip.set(qn("r:embed"), dst.part.relate_to(part, RT.IMAGE))
    return dst


def page_cover(prs):
    """封面：整页复制 ppt/source/封面_排版完成.pptx，并挪到最前面。"""
    from pptx import Presentation
    src = Presentation(COVER_SRC)
    slide = _copy_slide(src, 0, prs)
    lst = prs.slides._sldIdLst
    ids = list(lst)
    lst.remove(ids[-1])
    lst.insert(0, ids[-1])
    return slide


def page1(prs):
    s = blank(prs)
    header(s, TITLE, SUBTITLE, ACCENT)

    W, GAP = 2.72, 0.34
    X0, H = 0.70, 0.86
    Y_TOP, Y_BOT = 1.50, 2.56
    XS = [X0 + i * (W + GAP) for i in range(4)]

    top, bottom = STEPS[:4], STEPS[4:]
    for i, (num, label) in enumerate(top):
        x = XS[i]
        card = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(Y_TOP),
                                  Inches(W), Inches(H))
        card.fill.solid(); card.fill.fore_color.rgb = WHITE
        card.line.color.rgb = LINE; card.line.width = Pt(1.2)
        card.shadow.inherit = False
        card.adjustments[0] = 0.16
        textbox(s, x + 0.14, Y_TOP, W - 0.28, H,
                [([(num + "  ", 13, True, ACCENT), (label, 13, True, INK)], 0)],
                anchor=MSO_ANCHOR.MIDDLE)
        if i < 3:
            chevron(s, x + W + 0.045, Y_TOP + H / 2 - 0.09, GAP - 0.09, 0.18)

    for j, (num, label) in enumerate(bottom):
        col = 3 - j
        x = XS[col]
        card = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(Y_BOT),
                                  Inches(W), Inches(H))
        card.fill.solid(); card.fill.fore_color.rgb = WHITE
        card.line.color.rgb = LINE; card.line.width = Pt(1.2)
        card.shadow.inherit = False
        card.adjustments[0] = 0.16
        textbox(s, x + 0.14, Y_BOT, W - 0.28, H,
                [([(num + "  ", 13, True, DEEP), (label, 13, True, INK)], 0)],
                anchor=MSO_ANCHOR.MIDDLE)
        if j < 3:
            chevron(s, x - GAP + 0.045, Y_BOT + H / 2 - 0.09, GAP - 0.09, 0.18, left=True)

    turn = s.shapes.add_shape(MSO_SHAPE.DOWN_ARROW, Inches(XS[3] + W / 2 - 0.10),
                              Inches(Y_TOP + H + 0.02), Inches(0.20),
                              Inches(Y_BOT - Y_TOP - H - 0.04))
    turn.fill.solid(); turn.fill.fore_color.rgb = ACCENT
    turn.line.fill.background(); turn.shadow.inherit = False

    # 五个模块各做什么
    textbox(s, 0.70, 3.62, 11.90, 0.28,
            [("五个模块各自回答一个问题", 11, True, DEEP, 0)])
    mw = (11.90 - 0.18 * 4) / 5
    for i, (name, desc) in enumerate(MODULES):
        x = 0.70 + i * (mw + 0.18)
        card = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(3.92),
                                  Inches(mw), Inches(0.92))
        card.fill.solid(); card.fill.fore_color.rgb = BAND
        card.line.fill.background(); card.shadow.inherit = False
        card.adjustments[0] = 0.12
        textbox(s, x + 0.10, 3.98, mw - 0.20, 0.80,
                [(name, 12, True, ACCENT, 3), (desc, 9.5, False, GREY, 0)],
                align=PP_ALIGN.CENTER)

    band = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.70), Inches(5.02),
                              Inches(11.90), Inches(0.58))
    band.fill.solid(); band.fill.fore_color.rgb = BAND
    band.line.fill.background(); band.shadow.inherit = False
    band.adjustments[0] = 0.20
    textbox(s, 0.96, 5.13, 11.40, 0.36, [(INVARIANTS, 10.5, True, DEEP, 0)],
            anchor=MSO_ANCHOR.MIDDLE)

    textbox(s, 0.70, 5.78, 0.85, 0.34, [("交接", 12, True, ACCENT, 0)])
    textbox(s, 1.30, 5.78, 11.30, 0.62,
            [([(HANDOVER_PRE, 12, False, GREY),
               (HANDOVER_BRACE, 15, True, DEEP),
               (HANDOVER_POST, 12, False, GREY)], 0)])



    s.notes_slide.notes_text_frame.text = (
        "蛇形读法：上排 ①→④，右端转弯向下，下排 ⑤→⑧ 向左。八步是一条线，每一步都被前一步的实测逼出来。\n"
        "下半部分五个卡片说明我们到底交付了什么能力：认卡、看空位、看货架、看手、拦危险——每个只回答一个问题。\n"
        "①②③ 判定本身的三次收窄；④ Ubuntu 适配；⑤ 没有急停才加 guard；⑥⑦ 接口对齐与 PhysBrain 互补；⑧ 真机调优（唯一未闭合）。"
    )
    return s


def page_steps(prs):
    s = blank(prs)
    header(s, S_TITLE, S_SUB, ACCENT)

    figs = ["step1_raw.png", "step2_points.png", "step3_verdict.png"]
    iw, ih = 3.70, 3.70 * 1160 / 1840
    xs = [0.70, 4.80, 8.90]
    for i, ((label, desc), path) in enumerate(zip(STEPS3, figs)):
        x = xs[i]
        s.shapes.add_picture(os.path.join(HERE, "figs", path),
                             Inches(x), Inches(1.42), Inches(iw), Inches(ih))
        frame = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(1.42),
                                   Inches(iw), Inches(ih))
        frame.fill.background()
        frame.line.color.rgb = LINE; frame.line.width = Pt(1.25)
        frame.shadow.inherit = False
        textbox(s, x, 1.42 + ih + 0.14, iw, 0.32, [(label[0], 15, True, ACCENT, 0)])
        textbox(s, x + 0.34, 1.42 + ih + 0.16, iw - 0.34, 0.32, [(label[2:], 13, True, INK, 0)])
        for k, line in enumerate(desc.split("\n")):
            textbox(s, x, 1.42 + ih + 0.52 + k * 0.28, iw, 0.27,
                    [(line, 10, False, GREY, 0)])

    band = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.70), Inches(5.62),
                              Inches(11.90), Inches(0.62))
    band.fill.solid(); band.fill.fore_color.rgb = BAND
    band.line.fill.background(); band.shadow.inherit = False
    band.adjustments[0] = 0.18
    textbox(s, 0.94, 5.74, 11.45, 0.40, [(DEMO, 10.5, True, DEEP, 0)],
            anchor=MSO_ANCHOR.MIDDLE)

    textbox(s, 0.70, 6.42, 11.90, 0.50,
            [("一句话：模型负责「点在哪」，我们负责「落哪张、能不能信」。"
              "它看不出来的时候，我们宁可说「不知道」，也不猜一张。", 11, False, GREY, 0)])

    add_links(s, 0.70, 7.02, 11.90, [
        ("两个 bat 都在这里：", "打开程序文件夹", ".."),
    ])

    s.notes_slide.notes_text_frame.text = (
        "三张图就是整条链路，从左到右：原始画面 → 21 个关键点 → 只留食指尖并给结论。\n"
        "① 输入只有一张图，不依赖标定板、不依赖机器人联网。\n"
        "② 模型先找手掌再逐节数手指，每个点是 x,y 坐标；8 号点是食指尖。\n"
        "③ 我们只用 8 号点：落在某张卡的框里就判这张，落在框外就找最近的卡；认不出、手不完整就答「不知道」。\n"
        "这三张图来自真实测试照片 test1（判定：雪碧）。现场可以用摄像头现拍一张，30 秒内出同样的图。"
    )
    return s


def page_log(prs):
    s = blank(prs)
    header(s, LOG_TITLE, LOG_SUB, DEEP)

    row_h = Inches(0.46)
    tbl = s.shapes.add_table(len(ROWS) + 1, 3, Inches(0.70), Inches(1.48),
                             Inches(11.90), row_h * (len(ROWS) + 1)).table
    tbl.columns[0].width = Inches(2.95)
    tbl.columns[1].width = Inches(2.70)
    tbl.columns[2].width = Inches(6.25)
    tbl.rows[0].height = Inches(0.38)
    for r in range(1, len(ROWS) + 1):
        tbl.rows[r].height = row_h

    def cell(pos, text, size, bold, color, fill):
        c = tbl.cell(pos[0], pos[1])
        c.fill.solid(); c.fill.fore_color.rgb = fill
        c.margin_left = Inches(0.10); c.margin_right = Inches(0.06)
        c.margin_top = Inches(0.01); c.margin_bottom = Inches(0.01)
        c.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = c.text_frame.paragraphs[0]
        p.text = ""
        r = p.add_run(); r.text = text
        r.font.size = Pt(size); r.font.bold = bold
        r.font.color.rgb = color; r.font.name = "Microsoft YaHei"

    for c, t in enumerate(("我们试了什么", "当时看到什么", "因此怎么改")):
        cell((0, c), t, 10.5, True, WHITE, DEEP)
    for i, (name, status, symptom, fix) in enumerate(ROWS, start=1):
        fill = ZEBRA if i % 2 == 0 else WHITE
        color = RED if status == "FAIL" else ACCENT
        badge = "✗" if status == "FAIL" else "!"
        cell((i, 0), name, 9.5, True, INK, fill)
        cell((i, 1), f"{badge} {symptom}", 9.5, True, color, fill)
        cell((i, 2), fix, 9.5, False, GREY, fill)

    band = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.70), Inches(6.62),
                              Inches(11.90), Inches(0.44))
    band.fill.solid(); band.fill.fore_color.rgb = BAND
    band.line.fill.background(); band.shadow.inherit = False
    band.adjustments[0] = 0.22
    textbox(s, 0.90, 6.69, 11.55, 0.30, [(LOG_SUMMARY, 8.5, True, DEEP, 0)],
            anchor=MSO_ANCHOR.MIDDLE)

    s.notes_slide.notes_text_frame.text = (
        "左边是我们试的东西，中间是当时看到的现象，右边是因此改的规则。评委问「怎么保证不是拍脑袋」，指这页。\n"
        "重点三条：靠「手指挡住哪张」判断，24 张里 22 张都判错；人眼核对发现指芬达却被判成雪碧；"
        "有一张结论对但指尖标错 120 像素（给结论加可信度标记）。"
    )
    return s


prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)
page_cover(prs)
page1(prs)
page_steps(prs)
page_log(prs)
out = "ppt/视觉设计演化_四页.pptx"
prs.save(out)
print("saved", out, "slides:", len(prs.slides))





