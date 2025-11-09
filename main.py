import os
import logging
import asyncio
import re
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, types
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command 
from google import genai

# --- 1. Настройка и Инициализация ---
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# Настройка логирования
logging.basicConfig(level=logging.INFO)

# Инициализация Telegram: ИСПОЛЬЗУЕМ ParseMode.HTML
try:
    bot = Bot(
        token=TELEGRAM_BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML) 
    )
    dp = Dispatcher()
except Exception as e:
    logging.error(f"Ошибка инициализации Telegram Bot: {e}")
    exit()

# Инициализация клиента Gemini
try:
    client = genai.Client(api_key=GEMINI_API_KEY)
    GEMINI_MODEL = "gemini-2.5-flash"
    logging.info("Gemini API Client successfully initialized.")
except Exception as e:
    logging.error(f"Ошибка инициализации Gemini API. Проверьте GEMINI_API_KEY: {e}")
    exit()


def trim_leading_spaces(text):
    """Удаляет лишние пробелы в начале каждой строки."""
    if text is None:
        return ""
    lines = text.split('\n')
    trimmed_lines = [line.lstrip() for line in lines]
    return '\n'.join(trimmed_lines)

def clean_html_response(text):
    """
    Удаляет неподдерживаемые Telegram HTML-теги и агрессивно контролирует пробелы.
    """
    if not text:
        return ""
    
    # 1. Теги, которые ломают Telegram HTML (удаляем)
    unsupported_tags = [
        '<p>', '</p>', '<br>', '<br/>', 
        '<html>', '</html>', '<body>', '</body>', 
        '<head>', '</head>', '<!DOCTYPE html>',
        '<ol>', '</ol>', '<ul>', '</ul>', '<li>', '</li>',
        '<table>', '</table>', '<tr>', '</tr>', '<td>', '</td>', '<th>', '</th>'
    ]
    
    for tag in unsupported_tags:
        text = text.replace(tag, '')
        
    # 2. АГРЕССИВНЫЙ КОНТРОЛЬ ПРОБЕЛОВ: 
    # Заменяем последовательности из ДВУХ и более переносов строки на ДВА переноса (\n\n). 
    # Это позволяет сохранить разделитель между блоками, но убрать пустые строки внутри блоков.
    text = re.sub(r'\n{2,}', '\n\n', text)
    
    # 3. Убираем любые пробелы, которые могли остаться в начале/конце.
    return text.strip()


def escape_for_message(text):
    """Экранирует символы HTML для безопасного отображения в HTML-сообщении."""
    if text is None:
        return ""
    text = text.replace('&', '&amp;')
    text = text.replace('<', '&lt;')
    text = text.replace('>', '&gt;')
    text = text.replace('*', '&#42;')
    text = text.replace('_', '&#95;')
    return text

# --- 2. Системные инструкции для Gemini (ФИНАЛЬНЫЙ ФОРМАТ) ---
SYSTEM_INSTRUCTION = (
    "Ты — Telegram-бот, который предоставляет подробную и актуальную информацию о футболистах. "
    "Используй Google Search для поиска фактов. Отвечай всегда строго в формате HTML. "
    "Ответ должен быть на русском языке. "
    
    "ВАЖНОЕ ПРАВИЛО: Названия команд и лиг (включая текущую команду) должны быть указаны ТОЛЬКО на английском языке (например, 'Inter Miami CF', 'La Liga', 'Ligue 1'). Остальной текст, включая заголовки, должен быть на русском. "
    
    "СТРУКТУРА: Раздели ответ строго на два смысловых блока: 1) Основная информация и 2) История команд. "
    
    "1. ОСНОВНАЯ ИНФОРМАЦИЯ: "
    "Начни с заголовка 'Информация о футболисте:'. Далее на новой строке укажи фото через тег <a>: <a href='URL_фото'>Фото игрока</a>. "
    "Сразу после этого, без пустых строк, перечисли все данные (имя, возраст, команда). Каждый пункт должен начинаться с эмодзи 🔹, за которым идет <b>жирный заголовок</b>. "
    "КЛЮЧЕВОЕ ПРАВИЛО: Между пунктами используй ТОЛЬКО ОДИН перенос строки (\\n)."
    
    "2. ИСТОРИЯ КОМАНД: "
    "Отдели этот блок от первого ДВУМЯ переносами строки (\\n\\n). Начни с заголовка '⚽️ История предыдущих команд/лиг:'. "
    "Все последующие пункты (молодежные, профессиональные клубы) должны быть разделены ТОЛЬКО ОДНИМ переносом строки (\\n). "
    
    "Обязательно используй HTML-теги <a> и <b>. НЕ ИСПОЛЬЗУЙ СИМВОЛЫ MARKDOWN (*, **). "
    "НЕ ДОБАВЛЯЙ ЛИШНИХ ПРОБЕЛОВ в начале строк. НЕ ИСПОЛЬЗУЙ ТЕГИ <p>, <br>, <html>, <body>, <ul>, <li>, <table>."
)

# Инструменты: Включаем встроенный Google Search (Grounding)
TOOLS = [{"google_search": {}}]

# --- 3. Обработчики команд ---

@dp.message(Command('start', 'help')) 
async def send_welcome(message: types.Message):
    """Ответ на команду /start и /help."""
    # HTML-форматирование
    welcome_text = (
        "Привет! Я бот, предоставляющий информацию о футболистах.\n\n"
        "Просто <b>напиши имя и фамилию</b> игрока (например, <code>Pickford Jordan</code> или <code>Лионель Месси</code>),\n"
        "и я найду для тебя полную сводку!"
    )
    await message.answer(welcome_text)

@dp.message()
async def handle_player_query(message: types.Message):
    """Обработка запроса игрока через Gemini API с использованием Grounding."""
    player_name = message.text.strip()
    
    if not player_name:
        return

    # Экранируем имя игрока для безопасной отправки во временном сообщении (HTML-экранирование)
    safe_player_name_for_telegram = escape_for_message(player_name)
    
    # Используем <b> для жирного шрифта в HTML-сообщении
    temp_message = await message.answer(f"⚽ Ищу информацию о... <b>{safe_player_name_for_telegram}</b>")

    # Для поиска в Gemini используем оригинальное, неэкранированное имя
    full_prompt = (
        f"Найди всю необходимую информацию о футболисте: {player_name} (включая URL его фото, "
        "возраст, страну, дату рождения, текущую команду, номер, позицию, предыдущие клубы и лиги). "
        "Сформируй полный ответ для Telegram, используя системные инструкции."
    )
    
    try:
        # Получаем ответ от Gemini
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=full_prompt,
            config={
                "system_instruction": SYSTEM_INSTRUCTION,
                "tools": TOOLS, 
                "temperature": 0.2
            }
        )
        
        final_response_text = response.text.strip()

        await temp_message.delete()
        
        # 1. Очистка текста от лишних пробелов в начале строк
        cleaned_text = trim_leading_spaces(final_response_text)
        
        # 2. ФИНАЛЬНАЯ ОЧИСТКА HTML (удаление/замена неподдерживаемых тегов и контроль пробелов)
        final_safe_html = clean_html_response(cleaned_text)
        
        # Отправляем форматированный ответ
        await message.answer(final_safe_html)

    except Exception as e:
        # Обработка ошибки TelegramBadRequest
        logging.error(f"Ошибка при обращении к Gemini API: {e}")
        
        try:
            await temp_message.delete()
        except:
            pass 
            
        error_text = (
            "⚠️ К сожалению, произошла ошибка при поиске информации. "
            "Попробуйте еще раз или проверьте правильность имени игрока."
        )
        await message.answer(error_text)

# --- 4. Запуск бота ---
async def main():
    """Запуск процесса поллинга бота."""
    logging.info("Starting bot...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())