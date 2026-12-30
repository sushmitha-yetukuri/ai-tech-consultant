## Part 3: Article index

Normalized `Article` JSON files are chunked by section and indexed through `retrieval.index.ArticleIndexer`. Set `DATABASE_URL`, `GEMINI_GEMINI_EMBEDDING_MODEL`, `GEMINI_EMBEDDING_MODEL`, and `EMBEDDING_DIMENSIONS`, then run `python -m retrieval.run_index`. The SDK uses gemini-embedding-001 with 1024 dimensions and L2 normalization. Images are described with Gemini when `GEMINI_API_KEY` and `MODEL_STRONG` are configured; fetches are bounded by type and size, and descriptions are reused by content hash when an article is updated. Retrieval supports vector, Postgres keyword, and reciprocal-rank-fused hybrid modes. A page's active flag is checked on every search, and upserts replace existing chunks in a transaction.

Chunk sizing can be changed with `ChunkSettings`; inject another `EmbeddingProvider` to switch vector models. Run the Task 1 tests from this folder with `PYTHONPATH=. pytest -c pytest.ini` and `PYTHONPATH=. pytest ingestion/tests`.
