import os
from typing import List, Dict
from docx import Document as DocxDocument
from llama_index.core import Settings, VectorStoreIndex, Document
from llama_index.core.node_parser import SimpleNodeParser
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.llms.ollama import Ollama
from llama_index.core.query_engine import RetrieverQueryEngine
from collections import defaultdict
import shutil
import numpy as np
import chromadb
from llama_index.vector_stores.chroma import ChromaVectorStore
from sklearn.datasets import dump_svmlight_file
from llama_index.core.query_engine.retriever_query_engine import QueryBundle


# === Настройка LLM и Embedding ===
system_prompt = (
    "ВСЕГДА ОТВЕЧАЙ ТОЛЬКО НА РУССКОМ ЯЗЫКЕ!!! Отвечай кратко и по факту. "
    "Я не могу сам ничего смотреть в документах."
)
Settings.llm = Ollama(
    model="mistral",
    request_timeout=180.0,
    system_prompt=system_prompt,
    model_kwargs={
        "temperature": 0.2,
        "top_p": 0.8,
        "top_k": 20,
        "repeat_penalty": 1.15,
        "num_predict": 300
    }
)

Settings.embed_model = HuggingFaceEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")
    # Settings.embed_model = HuggingFaceEmbedding(model_name="ai-forever/sbert_large_nlu_ru")

embed_model = Settings.embed_model  # для удобства

chroma_client = chromadb.PersistentClient(path="./chroma_db")

chroma_collection = chroma_client.get_or_create_collection(
    name="document_blocks",
    metadata={"hnsw:space": "cosine"}  # ← ОЧЕНЬ ВАЖНО!
)

vector_store = ChromaVectorStore(chroma_collection=chroma_collection)


# === Функция проверки заголовков ===
def is_strong_heading(paragraph) -> bool:
    text = paragraph.text.strip()
    if not text:
        return False

    blacklist = {
        "о программе", "обязательства", "обязанности", "участники программы",
        "условия программы", "механизм конкурсного отбора", "работа с победителями конкурсного отбора"
    }
    if text.lower().strip(":") in blacklist or text.endswith(":"):
        return False

    runs = [run for run in paragraph.runs if run.text.strip()]
    if not runs:
        return False
    if all(run.bold for run in runs):
        return True
    for run in runs:
        try:
            if run.font.size and run.font.size.pt >= 15:
                return True
        except:
            continue
    return False


# === Косинусное сходство ===
def cosine_similarity(vec1: np.ndarray, vec2: np.ndarray) -> float:
    return float(np.dot(vec1, vec2) / (np.linalg.norm(vec1) * np.linalg.norm(vec2)))


# === Теги для классификации ===
DIRECT_TAG_KEYWORDS = {
    "Студенческое объединение": ["сно", "студенческое объединение", "научное объединение"],
    "Финансы": ["стипенд", "грант", "выплат"],
    "Администрация": ["ректор", "управление", "администрация", "организация", "мероприятие"],
    "Спорт": ["спорт", "спортивная", "команда", "сборная", "физическая культура"],
    "Дополнительное образование": ["курсы", "мастер-класс", "обучение", "семинар"]
}

VECTOR_TAG_KEYWORDS = {
    "Студенческое объединение": ["студенческое объединение", "отряд", "коворкинг", "бюро", "СНО", "общество", "центр"],
    "Финансы": ["стипендия", "финансы", "выплаты", "гранты"],
    "Администрация": ["ректор", "управление", "организация", "мероприятие"],
    "Спорт": ["спорт", "спортивная", "соревнование", "тренер", "матч", "чемпионат"],
    "Дополнительное образование": ["курсы", "мастер-класс", "обучение", "семинар", "вебинар"]
}

def get_embedding(text: str) -> np.ndarray:
    # Используем приватный метод _embed
    vec = embed_model._embed([text])[0]
    vec_normalized = np.array(vec) / np.linalg.norm(vec)
    return np.array(vec_normalized)

VECTOR_TAG_EMBEDDINGS = {
    tag: [get_embedding(kw) for kw in kws]
    for tag, kws in VECTOR_TAG_KEYWORDS.items()
}

def assign_tags_to_block(text: str, title: str, top_k: int = 1) -> List[str]:
    title_lower = title.lower()
    # Прямой поиск
    for tag, keywords in DIRECT_TAG_KEYWORDS.items():
        for kw in keywords:
            if kw in title_lower:
                return [tag]
    # Векторный поиск
    block_emb = get_embedding(text)
    tag_scores = {}
    for tag, emb_list in VECTOR_TAG_EMBEDDINGS.items():
        max_sim = max(cosine_similarity(block_emb, emb) for emb in emb_list)
        tag_scores[tag] = max_sim
    top_tags = sorted(tag_scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
    return [tag for tag, _ in top_tags]


# === Разбиение DOCX на блоки ===
def extract_blocks_from_docx(path: str) -> list[Document]:
    docx = DocxDocument(path)
    blocks = []
    current_title = None
    current_content = []

    for para in docx.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        if is_strong_heading(para):
            if current_title and current_content:
                full_text = current_title + "\n" + "\n".join(current_content)
                weighted_text = current_title * 2 + " " + " ".join(current_content)
                tags = assign_tags_to_block(weighted_text, current_title)
                tags_str = ",".join(tags)  # ["Финансы", "Администрация"] → "Финансы,Администрация"
                blocks.append(Document(
                    text=full_text,
                    metadata={"title": current_title, "source": os.path.basename(path), "tags": tags_str}
                ))
            current_title = text
            current_content = []
        else:
            current_content.append(text)

    if current_title and current_content:
        full_text = current_title + "\n" + "\n".join(current_content)
        weighted_text = current_title * 2 + " " + " ".join(current_content)
        tags = assign_tags_to_block(weighted_text, current_title)
        tags_str = ",".join(tags)  # ["Финансы", "Администрация"] → "Финансы,Администрация"
        blocks.append(Document(
            text=full_text,
            metadata={"title": current_title, "source": os.path.basename(path), "tags": tags_str}
        ))

    return blocks


# === Обработка новых файлов ===
def process_new_files():
    print("\n📂 Обработка новых файлов...")
    new_dir = "new docs"
    loaded_dir = "loaded docs"
    os.makedirs(loaded_dir, exist_ok=True)

    files = [f for f in os.listdir(new_dir) if f.lower().endswith(".docx") and not f.startswith("~$")]
    if not files:
        print("✅ Новых файлов нет.")
        return []

    all_blocks = []
    for filename in files:
        new_path = os.path.join(new_dir, filename)
        loaded_path = os.path.join(loaded_dir, filename)

        if os.path.exists(loaded_path):
            print(f"⚠️ Файл {filename} уже существует в '{loaded_dir}'. Пропуск.")
            continue

        try:
            blocks = extract_blocks_from_docx(new_path)
            all_blocks.extend(blocks)
            shutil.move(new_path, loaded_path)
            print(f"✅ Файл обработан и перемещён: {filename}")
        except Exception as e:
            print(f"⚠️ Не удалось обработать {filename}: {e}")

    return all_blocks



# === Проверка удалённых файлов и удаление их блоков из Chroma ===
def check_deleted_files(chroma_collection):
    print("\n🗑️ Проверка удалённых файлов...")

    data = chroma_collection.get(include=["metadatas"])
    sources = defaultdict(list)
    for idx, meta in enumerate(data["metadatas"]):
        source = meta.get("source")
        if source:
            sources[source].append(data["ids"][idx])

    current_files = set(os.listdir("loaded docs"))
    removed_sources = [src for src in sources if src not in current_files]

    if not removed_sources:
        print("✅ Все документы на месте, ничего не нужно удалять.")
        return

    print(f"❌ Найдено удалённых файлов: {len(removed_sources)}")
    for source in removed_sources:
        ids_to_delete = sources[source]
        chroma_collection.delete(ids=ids_to_delete)
        print(f"   - Удалено блоков из файла '{source}': {len(ids_to_delete)}")


# === Вывод статистики по блокам в Chroma ===
def show_block_stats(chroma_collection):
    count = chroma_collection.count()
    print(f"\n📊 Всего блоков в Chroma: {count}")

    if count == 0:
        return

    data = chroma_collection.get(include=["metadatas"])
    blocks_per_file = defaultdict(int)
    for meta in data["metadatas"]:
        source = meta.get("source", "Неизвестный источник")
        blocks_per_file[source] += 1

    print("📂 Распределение по файлам:")
    for file, count in sorted(blocks_per_file.items()):
        print(f"   - {file}: {count} блоков")

def get_normalized_embedding(text):
    vec = Settings.embed_model._embed([text])[0]
    return np.array(vec) / np.linalg.norm(vec)

# === Основной поток ===

# if __name__ == "__main__":
    # === Инициализация ChromaDB ===
    # chroma_client = chromadb.PersistentClient(path="./chroma_db")
    # chroma_collection = chroma_client.get_or_create_collection(name="document_blocks")
    # vector_store = ChromaVectorStore(chroma_collection=chroma_collection)

# === Загрузка или создание индекса ===
index = VectorStoreIndex.from_vector_store(vector_store)

# === Проверка удалённых файлов ===
# check_deleted_files(chroma_collection)

# === Обработка новых файлов ===
# new_blocks = process_new_files()
# if new_blocks:
#     print(f"🔄 Добавляем {len(new_blocks)} новых блоков в Chroma...")
#     for block in new_blocks:
#         emb = get_normalized_embedding(block.text)
#         index.insert(block, embeddings=[emb])  # ← передача нормализованного эмбеддинга
#     print("✅ Блоки добавлены.")
#
# === Статистика ===
# show_block_stats(chroma_collection)

# Создание query_engine
# retriever = index.as_retriever(
#     similarity_top_k=10,
#     include_embeddings=True  # ← Загрузить эмбеддинги
# )
# query_engine = create_query_engine()

from chromadb import PersistentClient
from docx.shared import Pt


def save_chroma_to_docx(output_filename: str):
    """
    Подключается к Chroma DB, загружает все блоки из коллекции `document_blocks`
    и сохраняет их в .docx файл. Каждый блок — это заголовок + текст.

    :param output_filename: Имя файла, в который сохранить блоки (например: "blocks_export.docx")
    """
    # print("🔌 Подключаюсь к базе Chroma...")
    # chroma_client = PersistentClient(path="./chroma_db")
    # chroma_collection = chroma_client.get_collection(name="document_blocks")

    print("📥 Загружаю все блоки из Chroma...")
    results = chroma_collection.get(include=["metadatas", "documents", "embeddings"])

    if not results['documents']:
        print("❌ Нет блоков для сохранения.")
        return

    print(f"📄 Найдено {len(results['documents'])} блоков. Формируем DOCX...")

    # Создаем документ
    doc = DocxDocument()

    for i in range(len(results['documents'])):
        doc_id = results['ids'][i]
        metadata = results['metadatas'][i]
        text = results['documents'][i]

        title = metadata.get("title", f"Блок без заголовка #{i + 1}")

        # Добавляем заголовок (жирный, размер 16)
        p_title = doc.add_paragraph()
        run_title = p_title.add_run(title)
        run_title.bold = True
        run_title.font.size = Pt(16)

        # Добавляем отступ (пустая строка)
        doc.add_paragraph()

        # Добавляем основной текст блока
        doc.add_paragraph(text)

        # Добавляем разделитель между блоками
        doc.add_paragraph("\n" + "-" * 40 + "\n")

    # Сохраняем в файл
    doc.save(output_filename)
    print(f"✅ Все блоки успешно сохранены в файл: {output_filename}")


def doc_to_chroma_main():

    #Проверка удалённых файлов
    check_deleted_files(chroma_collection)

    #Обработка новых файлов
    new_blocks = process_new_files()
    if new_blocks:
        print(f"🔄 Добавляем {len(new_blocks)} новых блоков в Chroma...")
        for block in new_blocks:
            emb = get_normalized_embedding(block.text)
            index.insert(block, embeddings=[emb])  # ← передача нормализованного эмбеддинга
        print("✅ Блоки добавлены.")

    show_block_stats(chroma_collection)

    # save_chroma_to_docx("blocks_export.docx")

doc_to_chroma_main()
