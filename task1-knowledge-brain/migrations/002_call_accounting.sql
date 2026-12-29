-- Unknown provider usage remains NULL rather than being recorded as zero.
ALTER TABLE llm_calls ALTER COLUMN tokens_in DROP NOT NULL;
ALTER TABLE llm_calls ALTER COLUMN tokens_out DROP NOT NULL;
ALTER TABLE llm_calls ALTER COLUMN cost DROP NOT NULL;
ALTER TABLE llm_calls ADD COLUMN request_id TEXT;
