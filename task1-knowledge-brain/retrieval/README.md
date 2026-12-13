## Part 3: Article index

Normalized `Article` JSON files are chunked by section and indexed through `retrieval.index.ArticleIndexer`. Set `DATABASE_URL`, `EMBEDDING_API_URL`, `EMBEDDING_MODEL`, and `EMBEDDING_DIM`, then run `python -m retrieval.run_index`. The embedding endpoint must implement the OpenAI-compatible embeddings response shape. Images are described with Claude when `ANTHROPIC_API_KEY` and `MODEL_STRONG` are configured; fetches are bounded by type and size, and descriptions are reused by content hash when an article is updated. Retrieval supports vector, Postgres keyword, and reciprocal-rank-fused hybrid modes. A page's active flag is checked on every search, and upserts replace existing chunks in a transaction.

Chunk sizing can be changed with `ChunkSettings`; inject another `EmbeddingProvider` to switch vector models. Run the Task 1 tests from this folder with `PYTHONPATH=. pytest -c pytest.ini` and `PYTHONPATH=. pytest ingestion/tests`.
