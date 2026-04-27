import os
import json
from typing import List, Dict
from pydantic import BaseModel
from openai import OpenAI
from dotenv import load_dotenv
import sys

# Добавляем путь к корню проекта, чтобы импортировать PDFFactory и Router
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from build_pdf import PDFFactory
from backend.core.llm_router import router

load_dotenv()

import re

def sanitize_filename(filename: str) -> str:
    """Очистка имени файла от кавычек, пробелов и спецсимволов."""
    # Убираем кавычки
    filename = filename.replace('"', '').replace("'", "")
    # Заменяем пробелы на подчеркивания
    filename = filename.replace(' ', '_')
    # Оставляем только буквы, цифры и подчеркивания
    filename = re.sub(r'[^\w\.-]', '', filename)
    return filename

class CompanyLead(BaseModel):
    name: str
    inn: str
    revenue: str
    okved: str
    pain_point: str
    contact_email: str

class HunterAgent:
    """
    Агент-Разведчик: Автономно ищет компании в РФ, 
    фильтрует по доходу и ОКВЭД, выявляет потенциальные боли через Hybrid Brain (OpenRouter).
    """
    
    def __init__(self, target_okveds: List[str], min_revenue: int):
        self.target_okveds = target_okveds
        self.min_revenue = min_revenue
        self.found_leads = []

    def search_by_okved(self, okved: str) -> List[Dict]:
        """
        Имитация поиска по Rusprofile / Контур.Фокус через Proxy.
        """
        print(f"[Hunter] Поиск компаний по ОКВЭД: {okved}...")
        # Имитируем найденные данные
        mock_data = [
            {
                "name": "Логистика Плюс",
                "inn": "7701998877",
                "revenue": 500_000_000,
                "employees": 120,
                "location": "Москва",
                "description": "Складская логистика, перевозки по РФ, 50 грузовиков."
            },
            {
                "name": "Транс-Урал Групп",
                "inn": "6605443322",
                "revenue": 1_200_000_000,
                "employees": 350,
                "location": "Екатеринбург",
                "description": "Международные перевозки, таможенное оформление, огромный штат диспетчеров."
            }
        ]
        return mock_data

    def qualify_lead_with_llm(self, company_data: Dict) -> str:
        """
        Использует Hybrid Brain (через Router) для анализа 'боли' компании.
        """
        prompt = f"""
        Проанализируй данные компании и сформулируй 1 конкретную 'боль', которую может решить ИИ-агент.
        Компания: {company_data['name']}
        Выручка: {company_data['revenue']} руб
        Сотрудников: {company_data['employees']}
        Описание: {company_data['description']}
        
        Ответь только одной фразой на русском языке.
        """
        
        # Используем аналитическую модель (DeepSeek V3 через OpenRouter)
        # В случае сбоя роутер сам переключится на Gemini Flash
        return router.complete(
            prompt=prompt,
            task_type="analyst",
            system_prompt="Ты - эксперт по автоматизации бизнес-процессов в РФ.",
            max_tokens=150
        )

    def run(self, generate_pdfs=False):
        print("=== Запуск Агента-Разведчика (AI Digital Service) ===")
        if not os.getenv("OPENROUTER_API_KEY"):
            print("[Warning] OPENROUTER_API_KEY не установлен. Будет использован fallback или ошибка.")

        # Инициализируем фабрику PDF
        pdf_factory = None
        if generate_pdfs:
            pdf_factory = PDFFactory(base_dir=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

        for okved in self.target_okveds:
            companies = self.search_by_okved(okved)
            for comp in companies:
                if comp["revenue"] >= self.min_revenue:
                    pain_point = self.qualify_lead_with_llm(comp)
                    lead = CompanyLead(
                        name=comp["name"],
                        inn=comp["inn"],
                        revenue=f"{comp['revenue']/1_000_000:.0f} млн руб",
                        okved=okved,
                        pain_point=pain_point,
                        contact_email=f"ceo@{comp['name'].lower().replace(' ', '')}.ru"
                    )
                    self.found_leads.append(lead)
                    print(f"[Hunter] Квалифицирован лид: {lead.name}")
                    print(f"         Выявленная боль (Hybrid Brain): {lead.pain_point}")

                    # Генерируем персонализированную презентацию
                    if pdf_factory:
                        safe_name = sanitize_filename(lead.name)
                        pdf_name = f"Presentation_{safe_name}.pdf"
                        context = {
                            "target_company": lead.name,
                            "pain_point": lead.pain_point,
                            "revenue": lead.revenue
                        }
                        pdf_factory.output_path = os.path.join(pdf_factory.base_dir, "outputs", pdf_name)
                        os.makedirs(os.path.dirname(pdf_factory.output_path), exist_ok=True)
                        pdf_factory.build("slides.json", context=context)
                        print(f"[Hunter] Сгенерирована презентация: {pdf_name}")
        
        return self.found_leads

if __name__ == "__main__":
    hunter = HunterAgent(target_okveds=["49.41"], min_revenue=100_000_000)
    # Запускаем с автоматической генерацией PDF
    results = hunter.run(generate_pdfs=True)
