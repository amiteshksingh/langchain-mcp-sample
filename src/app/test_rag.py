from langchain_community.vectorstores import Chroma

from src.app.config import load_settings
from src.app.rag_engine import get_google_embeddings

settings = load_settings()

db = Chroma(
    persist_directory=settings.rag_db_dir,
    embedding_function=
        get_google_embeddings(settings)
)

print("\nBANKING\n")

results = db.similarity_search(
    query="risk classification",
    k=5,
    filter={
        "industry": "banking"
    }
)

for r in results:
    print(r.metadata.get("fileName"))

print("\nHOSPITALITY\n")

results = db.similarity_search(
    query="refund eligibility",
    k=5,
    filter={
        "industry": "hospitality"
    }
)

for r in results:
    print(r.metadata.get("fileName"))