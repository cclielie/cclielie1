import streamlit as st
import pandas as pd
import numpy as np
import io
import math
from PIL import Image
import cv2
import ezdxf
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib import colors
import tempfile
import os
import json
from datetime import datetime

st.set_page_config(page_title="慧审·内装", layout="wide")
st.title("🏠 慧审·内装 - 内装工程智能审图与量核助手")
st.markdown("上传图纸或手动输入尺寸，自动计算工程量、损耗率及工艺合规性")

# 损耗率表
LOSS_RATE = {
    "800x800瓷砖": 0.05, "600x600瓷砖": 0.06, "300x600瓷片": 0.08,
    "木地板（工字拼）": 0.05, "木地板（人字拼）": 0.12, "石膏板": 0.10,
    "乳胶漆": 0.03, "墙纸": 0.10,
}

# 工艺合规规则库
RULES_DB = [
    {"id": 1, "condition": "卫生间墙面材料包含'腻子' or '乳胶漆'", "suggestion": "⚠️ 卫生间墙面应使用耐水腻子或瓷砖，避免受潮脱落"},
    {"id": 2, "condition": "石膏板吊顶跨度 > 3m and '伸缩缝' not in 备注", "suggestion": "⚠️ 吊顶跨度超过3m应设置伸缩缝，防止开裂"},
    {"id": 3, "condition": "地面找平厚度 > 50", "suggestion": "⚠️ 找平层过厚（>50mm），建议增设钢网或采用轻质找平砂浆"},
    {"id": 4, "condition": "踢脚线高度 < 50", "suggestion": "💡 踢脚线高度建议≥50mm，方便拖把清洁"},
]

def calculate_wall_area(perimeter, height, door_area=0, window_area=0):
    return max(0, perimeter * height - door_area - window_area)

def calculate_skirting_length(perimeter, door_widths=[]):
    return perimeter - sum(door_widths)

def recommend_loss_rate(material, room_complexity="normal"):
    base = LOSS_RATE.get(material, 0.05)
    if room_complexity == "complex":
        base += 0.03
    return min(base, 0.20)

def parse_dxf(file_bytes):
    dxf = ezdxf.read(io.BytesIO(file_bytes))
    msp = dxf.modelspace()
    areas = []
    for entity in msp.query("LWPOLYLINE POLYLINE"):
        if entity.is_closed:
            try:
                areas.append(entity.area())
            except:
                pass
    if not areas:
        st.warning("未在DXF中找到封闭多段线")
    return areas

def image_measurement(image):
    st.subheader("📏 图片测量工具")
    st.info("图片模式下请手动输入房间尺寸（建议使用“手动输入尺寸”模式更准确）")
    col1, col2 = st.columns(2)
    with col1:
        length_mm = st.number_input("房间长度 (mm)", value=4000)
    with col2:
        width_mm = st.number_input("房间宽度 (mm)", value=3000)
    area_m2 = (length_mm * width_mm) / 1e6
    st.success(f"估算面积：{area_m2:.2f} m²")
    return {"length_m": length_mm/1000, "width_m": width_mm/1000, "area_m2": area_m2}

def get_ai_suggestions(room_data, material_text, remarks):
    # 使用内置规则（免费，无需API）
    rule_output = []
    for rule in RULES_DB:
        if "卫生间" in remarks and "腻子" in rule["condition"]:
            rule_output.append(rule["suggestion"])
        if "吊顶跨度" in remarks and "伸缩缝" in rule["condition"]:
            rule_output.append(rule["suggestion"])
        if "找平" in remarks and "50" in rule["condition"]:
            rule_output.append(rule["suggestion"])
    rule_text = "\n".join(rule_output) if rule_output else "未发现明显工艺冲突"
    # 补充通用建议
    extra = f"\n💡 针对{room_data.get('length',0)}m×{room_data.get('width',0)}m的房间，{material_text}建议按实际尺寸排版，减少非整砖。"
    return rule_text + extra

def generate_pdf(calc_results, suggestions, room_name):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(name="Title", fontSize=16, alignment=1, spaceAfter=12)
    normal_style = styles["Normal"]
    story = []
    story.append(Paragraph(f"慧审·内装审核报告 - {room_name}", title_style))
    story.append(Spacer(1, 12))
    story.append(Paragraph(f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}", normal_style))
    story.append(Spacer(1, 12))
    data = [["项目", "数值", "单位"]]
    for k, v in calc_results.items():
        if isinstance(v, float):
            data.append([k, f"{v:.2f}", "m²" if "面积" in k or "量" in k else "m"])
        else:
            data.append([k, str(v), ""])
    table = Table(data)
    table.setStyle(TableStyle([('BACKGROUND', (0,0), (-1,0), colors.grey),
                               ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
                               ('ALIGN', (0,0), (-1,-1), 'CENTER'),
                               ('GRID', (0,0), (-1,-1), 0.5, colors.black)]))
    story.append(table)
    story.append(Spacer(1, 12))
    story.append(Paragraph("📌 工艺建议与合规提醒", styles["Heading2"]))
    for line in suggestions.split("\n"):
        story.append(Paragraph(line, normal_style))
        story.append(Spacer(1, 6))
    doc.build(story)
    buffer.seek(0)
    return buffer

# 主界面
input_method = st.radio("选择输入方式", ["手动输入房间尺寸", "上传图纸（DXF/图片）"])

if input_method == "手动输入房间尺寸":
    col1, col2 = st.columns(2)
    with col1:
        length_mm = st.number_input("房间长度 (mm)", min_value=500, value=4000, step=100)
    with col2:
        width_mm = st.number_input("房间宽度 (mm)", min_value=500, value=3000, step=100)
    height_mm = st.number_input("房间层高 (mm)", min_value=2000, value=2600, step=50)
    door_width_mm = st.number_input("门洞宽度 (mm)", value=900, step=50)
    window_area_m2 = st.number_input("窗户面积 (m²)", value=1.5, step=0.5)
    room_data = {
        "length": length_mm/1000, "width": width_mm/1000,
        "height": height_mm/1000, "door_width": door_width_mm/1000,
        "window_area": window_area_m2
    }
else:
    uploaded_file = st.file_uploader("上传文件", type=["dxf", "png", "jpg", "jpeg"])
    if uploaded_file is not None:
        file_type = uploaded_file.name.split(".")[-1].lower()
        if file_type == "dxf":
            areas = parse_dxf(uploaded_file.read())
            if areas:
                total_area = sum(areas) / 1e6
                st.success(f"识别总面积 {total_area:.2f} m²")
                length = math.sqrt(total_area)
                width = total_area / length
                room_data = {"length": length, "width": width, "height": 2.6, "door_width": 0.9, "window_area": 1.5}
            else:
                st.error("解析失败，请使用手动输入")
                room_data = {}
        else:
            image = Image.open(uploaded_file)
            st.image(image, caption="上传的图纸", use_column_width=True)
            room_data = image_measurement(image)

if 'room_data' in locals() and room_data:
    st.header("📊 工程量计算结果")
    length = room_data.get("length", 4)
    width = room_data.get("width", 3)
    height = room_data.get("height", 2.6)
    door_width = room_data.get("door_width", 0.9)
    window_area = room_data.get("window_area", 1.5)
    perimeter = 2 * (length + width)
    floor_area = length * width
    wall_area = calculate_wall_area(perimeter, height, door_area=0, window_area=window_area)
    ceiling_area = floor_area
    skirting_len = calculate_skirting_length(perimeter, [door_width])
    col1, col2, col3 = st.columns(3)
    col1.metric("地面/天花面积", f"{floor_area:.2f} m²")
    col2.metric("墙面面积（扣门窗）", f"{wall_area:.2f} m²")
    col3.metric("踢脚线长度", f"{skirting_len:.2f} m")
    st.subheader("📦 主材用量及损耗建议")
    material = st.selectbox("选择主要地面材料", list(LOSS_RATE.keys()))
    room_complex = st.radio("房间异形程度", ["normal", "complex"], horizontal=True)
    loss = recommend_loss_rate(material, room_complex)
    material_qty = floor_area * (1 + loss)
    st.write(f"- **{material}** 建议损耗率：{loss*100:.1f}%")
    st.write(f"- 预计采购量：{material_qty:.2f} m²（含损耗）")
    remarks = st.text_area("工艺备注（可选）", placeholder="例如：卫生间、吊顶跨度3.5m、找平厚度60mm...")
    if st.button("🔍 生成工艺建议及报告"):
        with st.spinner("分析中..."):
            full_suggestions = get_ai_suggestions(room_data, material, remarks)
            st.subheader("💡 审核建议")
            st.info(full_suggestions)
            calc_results = {
                "地面面积 (m²)": floor_area, "墙面面积 (m²)": wall_area,
                "天花面积 (m²)": ceiling_area, "踢脚线长度 (m)": skirting_len,
                f"{material} 建议采购量 (m²)": material_qty, "推荐损耗率": f"{loss*100:.1f}%"
            }
            pdf_buffer = generate_pdf(calc_results, full_suggestions, "房间审核")
            st.download_button("📄 下载PDF报告", data=pdf_buffer, file_name=f"huijs_report_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf", mime="application/pdf")
else:
    if input_method == "上传图纸（DXF/图片）" and 'uploaded_file' not in locals():
        st.info("请先上传文件")