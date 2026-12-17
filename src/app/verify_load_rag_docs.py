# src/app/verify_load_rag_docs.py

from src.app.config import load_settings
from src.app.rag_engine import load_source_documents

settings = load_settings()

docs = load_source_documents(settings)

print("\n===== DOCUMENTS LOADED =====\n")

for doc in docs:

    print(
        f"File={doc.metadata.get('fileName')} | "
        f"Industry={doc.metadata.get('industry')} | "
        f"Classification={doc.metadata.get('classification')}"
    )

print(
    f"\nTotal Documents = {len(docs)}\n"
)