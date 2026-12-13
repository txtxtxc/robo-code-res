"""生成一页 PPT：视觉模块设计演化（3 节点合并版）。"""

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

BG = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x1F, 0x2A, 0x37)
GREY = RGBColor(0x6B, 0x77, 0x85)
ACCENT = RGBColor(0xD9, 0x62, 0x2B)
DEEP = RGBColor(0x1B, 0x4B, 0x6B)
BAND = RGBColor(0xF2, 0xF5, 0xF8)
LINE = RGBColor(0xD8, 0xDE, 0xE6)

# 用户确认过的文案（勿改）
TITLE = "视觉模块设计演化"
SUBTITLE = " 普适流程 : 官方文档 -> 真实照片 ->用户核对，避免AI主动优化产生错觉"
INVARIANTS = "不变量　图像坐标+深度相机　·　不确定时返回unknown,降低风险　·　不讨论坐标,讨论个体"
CONCLUSION = "把「猜意图」降级为「几何判定」：用可测的阈值，替代不可控的模型能力。"

# 三节点：中间那格装用户给的三行
CARDS = [
    {"num": "①", "title": "初版：查表法", "w": 3.25, "color": ACCENT,
     "lines": ["模型给的坐标不可信"]},
    {"num": "②", "title": "优化判定", "w": 4.70, "color": ACCENT,
     "lines": ["贴纸落区：手指不总是盖住卡片",
               "指尖方向：提高指尖判定权重",
               "框内优先：指尖在框内却判给了邻居"]},
    {"num": "③", "title": "扩展：按环境配置", "w": 3.25, "color": DEEP,
     "lines": ["平视下面积不可靠"]},
]

prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)
slide = prs.slides.add_slide(prs.slide_layouts[6])

bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, prs.slide_height)
bg.fill.solid(); bg.fill.fore_color.rgb = BG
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


textbox(0.70, 0.46, 11.9, 0.72, [(TITLE, 32, True, INK, 0)])
textbox(0.70, 1.22, 11.9, 0.42, [(SUBTITLE, 12.5, False, GREY, 0)])
bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.42), Inches(0.50), Inches(0.10), Inches(0.66))
bar.fill.solid(); bar.fill.fore_color.rgb = ACCENT
bar.line.fill.background(); bar.shadow.inherit = False

BOX_H, GAP = 2.15, 0.34
Y0 = 2.05
x = 0.70
for i, card in enumerate(CARDS):
    w, color = card["w"], card["color"]
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(Y0),
                                   Inches(w), Inches(BOX_H))
    shape.fill.solid(); shape.fill.fore_color.rgb = BG
    shape.line.color.rgb = LINE; shape.line.width = Pt(1.25)
    shape.shadow.inherit = False
    shape.adjustments[0] = 0.05

    strip = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(Y0),
                                   Inches(w), Inches(0.10))
    strip.fill.solid(); strip.fill.fore_color.rgb = color
    strip.line.fill.background(); strip.shadow.inherit = False

    pad = 0.20
    body = [(card["num"], 12, True, color, 4), (card["title"], 17, True, INK, 14)]
    for ln in card["lines"]:
        body.append((ln, 11.5, False, GREY, 6))
    textbox(x + pad, Y0 + 0.16, w - 2 * pad, BOX_H - 0.32, body, anchor=MSO_ANCHOR.MIDDLE)

    x += w
    if i < len(CARDS) - 1:
        arrow = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW,
                                       Inches(x + 0.05), Inches(Y0 + BOX_H / 2 - 0.11),
                                       Inches(GAP - 0.10), Inches(0.22))
        arrow.fill.solid(); arrow.fill.fore_color.rgb = ACCENT
        arrow.line.fill.background(); arrow.shadow.inherit = False
        x += GAP

band = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.70), Inches(4.62),
                              Inches(11.90), Inches(0.70))
band.fill.solid(); band.fill.fore_color.rgb = BAND
band.line.fill.background(); band.shadow.inherit = False
band.adjustments[0] = 0.18
textbox(0.96, 4.76, 11.40, 0.42, [(INVARIANTS, 10.5, True, DEEP, 0)],
        align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.MIDDLE)

textbox(0.70, 5.55, 11.90, 0.50, [(CONCLUSION, 15, True, INK, 0)])

# 后续：交接形态（对方只吃图片、只吐 JSON）
textbox(0.70, 6.16, 0.85, 0.34, [("交接", 12, True, ACCENT, 0)])
textbox(1.30, 6.16, 11.30, 0.60,
        [("5 个独立模块 + 5 份 JSON 契约 + 一键自测：对方只传图片路径进来，"
          "我们只回 JSON、只建议 hold()，不碰运动。", 12, False, GREY, 0)])
textbox(0.70, 7.02, 11.90, 0.30,
        [("2026-12-12 · 视觉组 · 依据 24 张实测照片与官方文档核对", 9, False,
          RGBColor(0x9A, 0xA5, 0xB1), 0)])

slide.notes_slide.notes_text_frame.text = (
    "三格讲完，只讲「为什么改」。\n"
    "① 初版查表法：原以为模型会给可用坐标，读文档后发现坐标编码未确认，于是只保留「落区」思路。\n"
    "② 优化判定（三次收窄，都在同一件事上：怎么把落到哪张卡判准）：\n"
    "   · 贴纸落区——真人照片显示手指指两侧时并不覆盖贴纸，遮挡不能当主判据，改为落点判定；\n"
    "   · 指尖方向——外套与手指同色，差分/肤色/形状都失效，改用 21 个手部关键点，提高指尖判定权重；\n"
    "   · 框内优先——test15 指尖落在芬达框内却离雪碧卡心更近，被判成雪碧（真值芬达），改为框内优先 + 逐帧重定位。\n"
    "③ 扩展按环境配置：平视下面积不可靠，加手工框兜底；放物区用与空白帧的差分判空位；只面对 3 个环境，每环境一份 session。\n"
    "收尾：三条不变量——不做手眼标定、不确定就返回 unknown、只输出离散结果。"
)

out = "ppt/视觉设计演化_一页.pptx"
prs.save(out)
print("saved", out)

