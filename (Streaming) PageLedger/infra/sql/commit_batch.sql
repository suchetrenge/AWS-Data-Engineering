CREATE OR REPLACE PROCEDURE pl.commit_batch(
    p_generation VARCHAR, p_batch BIGINT, p_uri VARCHAR, p_hash VARCHAR,
    p_inputs INTEGER, p_valid INTEGER, p_rejected INTEGER, p_unique INTEGER
)
AS $$
DECLARE
    n BIGINT;
    inserted INTEGER;
BEGIN
    LOCK TABLE pl.writer_lock;
    IF p_inputs <= 0 OR p_valid < 0 OR p_rejected < 0
       OR p_inputs <> p_valid + p_rejected OR p_unique < 0 OR p_unique > p_valid
       OR (p_unique = 0 AND p_valid <> 0) THEN
        RAISE EXCEPTION 'Invalid batch counts';
    END IF;

    SELECT COUNT(*) INTO n FROM pl.batch_commits
    WHERE generation = p_generation AND batch_id = p_batch;
    IF n > 0 THEN
        SELECT COUNT(*) INTO n FROM pl.batch_commits
        WHERE generation = p_generation AND batch_id = p_batch
          AND manifest_uri = p_uri AND manifest_hash = p_hash
          AND input_count = p_inputs AND valid_count = p_valid AND rejected_count = p_rejected;
        IF n <> 1 THEN
            RAISE EXCEPTION 'Batch identity conflict';
        END IF;
        RETURN;
    END IF;

    inserted := 0;
    IF p_unique > 0 THEN
        IF p_generation !~ '^[A-Za-z0-9_-]+$' OR p_batch < 0
           OR p_uri !~ '^s3://[a-z0-9.-]+/staged/[A-Za-z0-9_-]+/[0-9]+/copy-[a-f0-9]{64}[.]json$'
           OR POSITION('/staged/' || p_generation || '/' || p_batch::VARCHAR || '/' IN p_uri) = 0
        THEN
            RAISE EXCEPTION 'Invalid COPY manifest URI';
        END IF;
        CREATE TEMP TABLE pl_commit_stage (LIKE pl.usage_fact);
        EXECUTE 'COPY pl_commit_stage FROM ' || QUOTE_LITERAL(p_uri)
             || ' IAM_ROLE default MANIFEST GZIP JSON ''auto'' TIMEFORMAT ''auto''';
        SELECT COUNT(*) INTO n FROM pl_commit_stage;
        IF n <> p_unique THEN
            RAISE EXCEPTION 'COPY row count mismatch';
        END IF;
        IF EXISTS (
            SELECT 1 FROM pl_commit_stage
            GROUP BY tenant_id, event_id, processing_version HAVING COUNT(*) > 1
        ) OR EXISTS (
            SELECT 1 FROM pl_commit_stage s JOIN pl.usage_fact f
            USING (tenant_id, event_id, processing_version)
            WHERE s.source_hash <> f.source_hash OR s.result_hash <> f.result_hash
        ) THEN
            RAISE EXCEPTION 'Fact identity conflict';
        END IF;
        INSERT INTO pl.usage_fact SELECT s.* FROM pl_commit_stage s
        WHERE NOT EXISTS (
            SELECT 1 FROM pl.usage_fact f WHERE f.tenant_id = s.tenant_id
              AND f.event_id = s.event_id AND f.processing_version = s.processing_version
        );
        GET DIAGNOSTICS inserted = ROW_COUNT;
        DROP TABLE pl_commit_stage;
    END IF;
    INSERT INTO pl.batch_commits (
        generation, batch_id, manifest_uri, manifest_hash,
        input_count, valid_count, rejected_count, inserted_count
    ) VALUES (p_generation, p_batch, p_uri, p_hash, p_inputs, p_valid, p_rejected, inserted);
END;
$$ LANGUAGE plpgsql SECURITY DEFINER;

REVOKE EXECUTE ON PROCEDURE pl.commit_batch(
    VARCHAR, BIGINT, VARCHAR, VARCHAR, INTEGER, INTEGER, INTEGER, INTEGER
) FROM PUBLIC;
