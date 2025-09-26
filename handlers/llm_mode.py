# handlers/llm_mode.py
from click import prompt
from llama_index.llms.ollama import Ollama
from aiogram import Router
from aiogram.types import Message
from aiogram.enums import ParseMode, ChatAction
from aiogram.filters import CommandStart
from urllib.parse import quote
import re
# from handlers.doc_to_chroma import query_engine, QueryBundle

try:
    from handlers.query_engine_load import create_query_engine
except ImportError:
    # Резервный путь — если handlers не найден
    from query_engine_load import create_query_engine

import asyncio
import logging
from aiogram.fsm.context import FSMContext

# === Логирование === #
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# === Роутер для ИИ-бота === #
llm_router = Router()


query_engine, QueryBundle = create_query_engine()

# @llm_router.message(CommandStart())
# async def start(message: Message):
#     await message.answer("Привет! Отправь мне свой вопрос")

from sentence_transformers import CrossEncoder

mistral_scorer = Ollama(
    model="mistral",
    request_timeout=60,
    temperature=0.2,
)

def rerank_with_mistral(query: str, nodes):
    if not nodes:
        return nodes

    scored_nodes = []

    for node in nodes:
        passage = node.node.get_text()
        prompt = (
            f"Оцени, насколько следующий текст отвечает на вопрос. "
            f"Ответь только числом от 0 до 1.\n\n"f"Вопрос: {query}\n\n"f"Текст:\n{passage}\n\n"f"Релевантность:"
        )
        try:
            response = mistral_scorer.complete(prompt).text.strip()
            score = float(response.split()[0].replace(",", "."))  # поддержка ',' как в '0,75'
        except Exception as e:
            print(f"⚠️ Ошибка при получении score от Mistral: {e}")
            score = 0.0

        node.score = score
        scored_nodes.append(node)

    return sorted(scored_nodes, key=lambda x: x.score, reverse=True)


cross_encoder = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2")  # Модель с поддержкой русского

def rerank_with_cross_encoder(query: str, nodes):
    if not nodes:
        return nodes

    texts = [node.node.get_text() for node in nodes]
    pairs = [(query, text) for text in texts]

    scores = cross_encoder.predict(pairs)

    for node, score in zip(nodes, scores):
        node.score = score  # перезаписываем bi-encoder score на cross-score

    # Сортируем от самого релевантного
    return sorted(nodes, key=lambda x: x.score, reverse=True)


@llm_router.message()
async def handle_query(message: Message):
    query = message.text.strip()
    if not query:
        await message.answer("❗ Пожалуйста, введите вопрос.")
        return

    typing_task = None

    async def keep_typing():
        try:
            while True:
                await message.bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
                await asyncio.sleep(4.5)
        except asyncio.CancelledError:
            pass

    try:
        typing_task = asyncio.create_task(keep_typing())

        query_bundle = QueryBundle(query_str=query)
        source_nodes = await asyncio.to_thread(query_engine.retrieve, query_bundle)
        print(source_nodes)

        # Добавляем reranking
        source_nodes = await asyncio.to_thread(rerank_with_mistral, query, source_nodes)
        print(source_nodes)

        response = await asyncio.to_thread(query_engine.synthesize, query_bundle=query_bundle, nodes=source_nodes)

        typing_task.cancel()
        await asyncio.gather(typing_task, return_exceptions=True)



        # Если найден подходящий заголовок, формируем ссылку по нему
        if source_nodes:
            best_node = None
            max_score = 0.35  # Пороговое значение

            for node_with_score in source_nodes:
                if node_with_score.score is not None and node_with_score.score > max_score:
                    max_score = node_with_score.score
                    best_node = node_with_score

            # Если найден подходящий заголовок, формируем ссылку по нему
            if best_node:
                title = best_node.node.metadata.get("title", "ИРНИТУ")
                cleaned_title = re.sub(r"^[\d\W_]+", "", title)  # Убираем мусор в начале
                cleaned_title = re.sub(r"[_\-\.]+", " ", cleaned_title)  # Заменяем -, _, . на пробел
                cleaned_title = re.sub(r"\s+", " ", cleaned_title).strip()  # Убираем лишние пробелы

                # 🔹 Ограничение длины (до 30 символов, обрезка по последнему целому слову)
                if len(cleaned_title) > 50:
                    shortened = cleaned_title[:50].rsplit(" ", 1)[0]
                else:
                    shortened = cleaned_title

                encoded_title_quote = quote(shortened)
                url = f"https://www.istu.edu/search/?search_phrase={encoded_title_quote}"
                tags = best_node.node.metadata.get("tags", [])
            else:
                # Если нет подходящих нод — ссылка на главную
                title = "Сайт ИРНИТУ"
                url = f"https://www.istu.edu"
                tags = []
        else:
            print("Источники не найдены")
            tags = []

        tags_str = (tags) if tags else "Нет тегов"
        reply = f"💬 <b>Ответ:</b>\n{response}\n\n🏷️ <b>Теги:</b> {tags_str}"

        await message.answer(reply, parse_mode=ParseMode.HTML)
        await message.answer(f'<a href="{url}">{shortened}</a>', parse_mode=ParseMode.HTML)

    except Exception as e:
        if typing_task:
            typing_task.cancel()
            await asyncio.gather(typing_task, return_exceptions=True)
        await message.answer(f"⚠️ Ошибка при обработке запроса: {e}")