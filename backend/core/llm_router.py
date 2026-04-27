"""
LLMRouter (Hybrid Brain) поверх LiteLLM.

Логика выбора модели:
- задача (task_type) маппится на цепочку моделей (primary + fallbacks)
- LiteLLM сам пробует primary, при неудаче переключается на fallbacks
- если в окружении заданы YANDEX_API_KEY и YANDEX_FOLDER_ID, YandexGPT
  ставится первым в цепочках analyst/fast (приоритет для 152-ФЗ)
- если задан ANTHROPIC_API_KEY, Claude вызывается напрямую (без OpenRouter)
- иначе используется OpenRouter (требует OPENROUTER_API_KEY)

Публичный интерфейс сохранён: `router.complete(prompt, task_type, ...)`.
"""
import os
from dotenv import load_dotenv
import litellm

load_dotenv()

litellm.drop_params = True
litellm.set_verbose = False


def _build_chains() -> dict[str, list[str]]:
    has_yandex = bool(os.getenv("YANDEX_API_KEY") and os.getenv("YANDEX_FOLDER_ID"))
    has_anthropic_direct = bool(os.getenv("ANTHROPIC_API_KEY"))

    claude_sonnet = "anthropic/claude-sonnet-4-6" if has_anthropic_direct else "openrouter/anthropic/claude-3.5-sonnet"
    claude_haiku = "anthropic/claude-haiku-4-5" if has_anthropic_direct else "openrouter/anthropic/claude-3.5-haiku"

    chains: dict[str, list[str]] = {
        "fast": [
            "openrouter/google/gemini-flash-1.5",
        ],
        "analyst": [
            "openrouter/deepseek/deepseek-chat",
            "openrouter/google/gemini-flash-1.5",
        ],
        "coder": [
            "openrouter/deepseek/deepseek-coder",
            claude_sonnet,
        ],
        "architect": [
            claude_sonnet,
            "openrouter/deepseek/deepseek-chat",
        ],
    }

    if has_yandex:
        # Приоритет YandexGPT для безопасной работы с РФ-данными (152-ФЗ).
        chains["fast"].insert(0, "yandex/yandexgpt-lite")
        chains["analyst"].insert(0, "yandex/yandexgpt")

    return chains


MODEL_CHAINS = _build_chains()


class LLMRouter:
    """Hybrid Brain через LiteLLM с автоматическим fallback по цепочке."""

    def complete(
        self,
        prompt: str,
        task_type: str = "analyst",
        system_prompt: str = "You are a helpful assistant.",
        temperature: float = 0.7,
        max_tokens: int = 1000,
    ) -> str:
        chain = MODEL_CHAINS.get(task_type) or MODEL_CHAINS["analyst"]
        primary, fallbacks = chain[0], chain[1:]

        print(f"[LLMRouter] {task_type} → {primary} (fallbacks: {fallbacks or 'none'})")
        try:
            response = litellm.completion(
                model=primary,
                fallbacks=fallbacks or None,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=30,
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            return f"Error: цепочка моделей исчерпана для task_type={task_type}. Последняя ошибка: {e}"


router = LLMRouter()
