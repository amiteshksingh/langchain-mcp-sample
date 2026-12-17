from langchain_community.vectorstores import Chroma

from src.app.config import load_settings
from src.app.rag_engine import get_google_embeddings

settings = load_settings()

db = Chroma(
    persist_directory=settings.rag_db_dir,
    embedding_function=
        get_google_embeddings(settings)
)

data = db.get()

print(
    f"Chunks = "
    f"{len(data['ids'])}"
)

print()

for metadata in data["metadatas"]:

    print(
        metadata.get("fileName"),
        metadata.get("industry"),
        metadata.get("classification")
    )