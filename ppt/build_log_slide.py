"""在现有单页 PPT 后追加第二页：试验日志（不动第一页）。"""

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

INK = RGBColor(0x1F, 0x2A, 0x37)
GREY = RGBColor(0x6B, 0x77, 0x85)
ACCENT = RGBColor(0xD9, 0x62, 0x2B)
DEEP = RGBColor(0x1B, 0x4B, 0x6B)
BAND = RGBColor(0xF2, 0xF5, 0xF8)
ZEBRA = RGBColor(0xFA, 0xFB, 0xFC)
RED = RGBColor(0xC0, 0x39, 0x2B)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)

TITLE = "试验日志：从「互相打架」到 23/24"
SUBTITLE = "13 组测试 · 24 张真实照片 · 31 项离线自测；每一条失败都对应一次规则改写"

ROWS = [
    ("合成图自测（首版规则）", "FAIL", "歧义恒不触发", "用「第二近÷最近」比值判歧义，点正落在卡上时分母≈0 → 改成「前两名距离差 < 带宽」"),
    ("24 张 · 遮挡法", "FAIL", "22/24 判成雪碧", "指两侧时手指并不覆盖卡片 → 遮挡降为辅助票，主判据改为落点"),
    ("差分找手（3 版启发式）", "FAIL", "三版互相矛盾", "大衣与手指同色同向，几何规则没有唯一解 → 换 MediaPipe 21 关键点"),
    ("置信度扫描 0.35→0.05", "WARN", "0.35 漏检 test11", "手腕落在画面外、手不完整 → 默认阈值降到 0.10"),
    ("关键点打点 test16", "WARN", "指尖偏约 120px", "模型把手指中段当指尖（DIP 比 PIP 还高）→ 加 tip_reliable=false 标注"),
    ("test15 真值核对", "FAIL", "判雪碧（真值芬达）", "指尖落在芬达框内，却离雪碧卡心更近 → 改「框内优先」，框外才比卡心"),
    ("面积比 → 绝对降幅", "FAIL", "系统性偏向小卡", "三张卡尺寸不同，比例不公平 → 改用绝对像素降幅"),
    ("分组合并间距 0.015→0.004", "FAIL", "雪碧与芬达并成一张", "全彩掩膜下间距过大 → 只合并外接框真正重叠的碎块"),
    ("面积挑 3 块", "FAIL", "选中背景杂志", "背景杂物面积与卡片同量级 → 加「完整入画 + 同一水平线」两条约束"),
    ("手持漂移", "FAIL", "距卡心虚高 156px", "用校准帧卡心算距离 → 每帧重新定位卡片"),
]

SUMMARY = ("汇总　13 组测试｜24 张真实照片（23 unique / 1 unknown，test14 手被画面切边属正确弃权）"
           "｜31 项离线自测全过｜Ubuntu 回归与 Windows 基准逐条一致")

prs = Presentation("ppt/视觉设计演化_一页.pptx")
slide = prs.slides.add_slide(prs.slide_layouts[6])

bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height)
bg.fill.solid(); bg.fill.fore_color.rgb = WHITE
bg.line.fill.background(); bg.shadow.inherit = False


def textbox(x, y, w, h, lines, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = 0
    tf.margin_top = tf.margin_bottom = 0
    for i, (text, size, bold, color, space) in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.space_after = Pt(space)
        r = p.add_run()
        r.text = text
        r.font.size = Pt(size)
        r.font.bold = bold
        r.font.color.rgb = color
        r.font.name = "Microsoft YaHei"
    return box


def set_cell(cell, text, size, bold, color, fill):
    cell.fill.solid(); cell.fill.fore_color.rgb = fill
    cell.margin_left = Inches(0.10); cell.margin_right = Inches(0.06)
    cell.margin_top = Inches(0.01); cell.margin_bottom = Inches(0.01)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = cell.text_frame.paragraphs[0]
    p.text = ""
    r = p.add_run(); r.text = text
    r.font.size = Pt(size); r.font.bold = bold
    r.font.color.rgb = color; r.font.name = "Microsoft YaHei"


textbox(0.70, 0.40, 11.9, 0.66, [(TITLE, 27, True, INK, 0)])
textbox(0.70, 1.02, 11.9, 0.40, [(SUBTITLE, 12, False, GREY, 0)])
bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.42), Inches(0.44), Inches(0.10), Inches(0.60))
bar.fill.solid(); bar.fill.fore_color.rgb = DEEP
bar.line.fill.background(); bar.shadow.inherit = False

row_h = Inches(0.455)
table_shape = slide.shapes.add_table(len(ROWS) + 1, 3, Inches(0.70), Inches(1.50),
                                     Inches(11.90), row_h * (len(ROWS) + 1))
table = table_shape.table
table.columns[0].width = Inches(3.00)
table.columns[1].width = Inches(2.55)
table.columns[2].width = Inches(6.35)
table.rows[0].height = Inches(0.40)
for r in range(1, len(ROWS) + 1):
    table.rows[r].height = row_h

for c, text in enumerate(("测试", "结果", "错因 → 改进")):
    set_cell(table.cell(0, c), text, 11, True, WHITE, DEEP)

for i, (name, status, symptom, fix) in enumerate(ROWS, start=1):
    fill = ZEBRA if i % 2 == 0 else WHITE
    color = RED if status == "FAIL" else ACCENT
    badge = "✗" if status == "FAIL" else "!"
    set_cell(table.cell(i, 0), name, 10, True, INK, fill)
    set_cell(table.cell(i, 1), f"{badge} {symptom}", 10, True, color, fill)
    set_cell(table.cell(i, 2), fix, 10, False, GREY, fill)

summary = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.70), Inches(6.62),
                                 Inches(11.90), Inches(0.44))
summary.fill.solid(); summary.fill.fore_color.rgb = BAND
summary.line.fill.background(); summary.shadow.inherit = False
summary.adjustments[0] = 0.22
textbox(0.90, 6.69, 11.55, 0.30, [(SUMMARY, 9, True, DEEP, 0)], anchor=MSO_ANCHOR.MIDDLE)

slide.notes_slide.notes_text_frame.text = (
    "这一页只干一件事：把「我们改过什么」变成可核查的证据链。\n"
    "读法：中间列是当时看到的现象，右边列是因此改的规则。评委若问「怎么保证不是拍脑袋」，指这页。\n"
    "重点讲三条：\n"
    "· 遮挡法 22/24 都判成雪碧——不是调参问题，是判据错了（手指指两侧时并不盖住卡片）；\n"
    "· test15 判雪碧、真值芬达——指尖其实落在芬达框内，却离雪碧卡心更近，所以改成「框内优先」；\n"
    "· test16 指尖偏 120px——模型把手指中段当指尖，因此加 tip_reliable 标注，而不是硬给答案。\n"
    "汇总：13 组测试、24 张照片、31 项离线自测全过、Ubuntu 回归与 Windows 逐条一致。"
)

out = "ppt/视觉设计演化_两页.pptx"
prs.save(out)
print("saved", out, "slides:", len(prs.slides))
