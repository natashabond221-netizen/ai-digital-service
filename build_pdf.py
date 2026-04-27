import os
import glob
import json
from jinja2 import Template
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import landscape, A4
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase import pdfmetrics
from reportlab.lib.utils import simpleSplit

class PDFFactory:
    def __init__(self, output_name="Digital_Presentation.pdf", base_dir=None):
        self.base_dir = base_dir or os.getcwd()
        self.output_path = os.path.join(self.base_dir, output_name)
        self.width, self.height = landscape(A4)
        self.font_registered = self._register_fonts()
        self.font_name = "Arial" if self.font_registered else "Helvetica"
        
        # Colors
        self.color_gold = (0.83, 0.68, 0.21)
        self.color_white = (1, 1, 1)
        self.color_light_gray = (0.9, 0.9, 0.9)
        self.color_dark_graphite = (0.1, 0.1, 0.1)

    def _register_fonts(self):
        font_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
        if os.path.exists(font_path):
            pdfmetrics.registerFont(TTFont("Arial", font_path))
            return True
        return False

    def _get_image_for_slide(self, slide_num):
        # Приоритет поиска фоновых изображений
        patterns = [f"slide_{slide_num}*_erased.png", f"slide_{slide_num}*.png"]
        for pattern in patterns:
            matches = glob.glob(os.path.join(self.base_dir, pattern))
            if matches:
                # Фильтрация артефактов
                clean = [m for m in matches if all(x not in m for x in ["cleaned", "translated", "blurred"])]
                if clean:
                    return sorted(clean)[-1]
        return None

    def draw_slide(self, c, data, context=None):
        context = context or {}
        img_path = self._get_image_for_slide(data["slide_num"])
        
        # Рендеринг фона
        if img_path and os.path.exists(img_path):
            c.drawImage(img_path, 0, 0, width=self.width, height=self.height)
            # Glassmorphism подложка
            c.setFillColorRGB(0.05, 0.05, 0.05, alpha=0.65)
            panel_width = self.width * 0.55
            c.rect(40, 40, panel_width, self.height - 80, fill=1, stroke=0)
        else:
            c.setFillColorRGB(*self.color_dark_graphite)
            c.rect(0, 0, self.width, self.height, fill=1, stroke=0)
            panel_width = self.width * 0.55

        # Рендеринг контента
        max_text_width = panel_width - 40
        left_margin = 60
        y_cursor = self.height - 90
        
        # 1. Заголовок
        title = Template(data["title"]).render(**context)
        font_size = 42 if data["slide_num"] == 1 else 32
        c.setFont(self.font_name, font_size)
        c.setFillColorRGB(*(self.color_white if data["slide_num"] == 1 else self.color_gold))
        
        title_lines = simpleSplit(title, self.font_name, font_size, max_text_width)
        for line in title_lines:
            c.drawString(left_margin, y_cursor, line)
            y_cursor -= (font_size * 1.2)
        
        y_cursor -= 10
        
        # 2. Подзаголовок
        subtitle = Template(data["subtitle"]).render(**context)
        sub_font_size = 24 if data["slide_num"] == 1 else 20
        c.setFont(self.font_name, sub_font_size)
        c.setFillColorRGB(*(self.color_gold if data["slide_num"] == 1 else self.color_light_gray))
        
        sub_lines = simpleSplit(subtitle, self.font_name, sub_font_size, max_text_width)
        for line in sub_lines:
            c.drawString(left_margin, y_cursor, line)
            y_cursor -= (sub_font_size * 1.3)
            
        y_cursor -= 20
        
        # 3. Основной текст
        body_font_size = 20 if data["slide_num"] == 1 else 18
        c.setFont(self.font_name, body_font_size)
        
        for text_block in data["text"]:
            rendered_text = Template(text_block).render(**context)
            lines = simpleSplit(rendered_text, self.font_name, body_font_size, max_text_width)
            
            for line in lines:
                # Стилизация текста
                if line.startswith("• "):
                    c.setFillColorRGB(*self.color_white)
                    c.drawString(left_margin + 15, y_cursor, line)
                elif any(line.startswith(x) for x in ["Q:", "A:", "-", "Окупаемость"]):
                    c.setFillColorRGB(*self.color_gold)
                    c.drawString(left_margin, y_cursor, line)
                else:
                    c.setFillColorRGB(*self.color_white)
                    c.drawString(left_margin, y_cursor, line)
                
                y_cursor -= (body_font_size * 1.4)
            y_cursor -= 8 # Интервал между абзацами

    def build(self, json_path, context=None):
        with open(json_path, 'r', encoding='utf-8') as f:
            slides_data = json.load(f)
            
        c = canvas.Canvas(self.output_path, pagesize=(self.width, self.height))
        for slide in slides_data:
            self.draw_slide(c, slide, context)
            c.showPage()
            
        c.save()
        print(f"PDF successfully created at: {self.output_path}")

if __name__ == "__main__":
    # Пример использования с контекстом для Jinja2
    factory = PDFFactory(output_name="AI_Digital_Service_Presentation.pdf")
    # Мы можем динамически подставлять данные, например имя заказчика
    context = {"target_company": "Газпром Нефть"} 
    factory.build("slides.json", context=context)
