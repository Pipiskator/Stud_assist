from llama_index.core.query_engine import RetrieverQueryEngine
from llama_index.vector_stores.chroma import ChromaVectorStore
from llama_index.core.query_engine.retriever_query_engine import QueryBundle
from llama_index.core import Settings, VectorStoreIndex, Document
from llama_index.core.node_parser import SimpleNodeParser
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.llms.ollama import Ollama
import chromadb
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

def create_query_engine():

    chroma_client = chromadb.PersistentClient(path="./chroma_db")

    chroma_collection = chroma_client.get_or_create_collection(
        name="document_blocks",
        metadata={"hnsw:space": "cosine"}  # ← ОЧЕНЬ ВАЖНО!
    )

    vector_store = ChromaVectorStore(chroma_collection=chroma_collection)

    index = VectorStoreIndex.from_vector_store(vector_store)

    # Создание query_engine
    retriever = index.as_retriever(
        similarity_top_k=10,
        # vector_store_query_mode="mmr",
        include_embeddings=True  # ← Загрузить эмбеддинги
    )
    query_engine = RetrieverQueryEngine.from_args(retriever)
    print("query_engine created")
    return query_engine, QueryBundle
