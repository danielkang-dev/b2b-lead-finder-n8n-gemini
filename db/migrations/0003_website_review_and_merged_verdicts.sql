-- 0003_website_review_and_merged_verdicts.sql: two changes to 0002 after Daniel's
-- review (Phase 2 step 2, 20 Oct 2026). 0002 was already applied to leadgen, so
-- they come here rather than by editing it.
--
-- 1. A website found by Brave that another company already has is not merged
--    automatically: the company is set aside for a hand check, and the check is
--    recorded as needs_review (with the website and the reason). Merges from a
--    website a source gave, or one entered by hand, stay automatic.
-- 2. Daniel's verdicts on a company that was later merged count for the company
--    it survives as, still ranked above the model's.


-- ============================================================================
-- 1. Website checks: a fourth outcome, needs_review, which keeps the website it
--    is about. The finder treats it like any other recent check (no new search).
-- ============================================================================

ALTER TABLE website_checks DROP CONSTRAINT website_checks_outcome_check;
ALTER TABLE website_checks DROP CONSTRAINT website_checks_found_has_domain;
ALTER TABLE website_checks
  ADD CONSTRAINT website_checks_outcome_check
    CHECK (outcome IN ('found', 'none', 'not_readable', 'needs_review')),
  ADD CONSTRAINT website_checks_website_when_found_or_review
    CHECK ((outcome IN ('found', 'needs_review')) = (domain IS NOT NULL)),
  ADD CONSTRAINT website_checks_review_has_reason
    CHECK (outcome <> 'needs_review' OR (note IS NOT NULL AND btrim(note) <> ''));

-- Same as 0002, except: a website from Brave that another company already has
-- is set aside ("check by hand") with a needs_review check, never merged.
-- Outcomes: updated, merged, blocked, set_aside.
CREATE OR REPLACE FUNCTION set_company_website(
  p_company_id bigint,
  p_domain     text,
  p_how        text,
  p_search_id  bigint DEFAULT NULL,
  p_note       text   DEFAULT NULL)
RETURNS TABLE (company_id bigint, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  v_root    bigint;
  v_owner   bigint;
  v_old     companies%ROWTYPE;
  v_merge   record;
  v_outcome text := 'updated';
  v_reason  text;
BEGIN
  PERFORM pg_advisory_xact_lock(54420, 2);

  v_root := surviving_company(p_company_id);
  SELECT * INTO v_old FROM companies c WHERE c.company_id = v_root;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Company % doesn''t exist', p_company_id USING ERRCODE = 'foreign_key_violation';
  END IF;
  IF EXISTS (SELECT 1 FROM do_not_contact d WHERE d.domain = p_domain) THEN
    RETURN QUERY SELECT v_root, 'blocked'::text, 'domain is on the do-not-contact list'::text;
    RETURN;
  END IF;

  SELECT surviving_company(c.company_id) INTO v_owner FROM companies c WHERE c.domain = p_domain;
  IF v_owner = v_root THEN
    NULL;  -- already its website: just record the check
  ELSIF v_owner IS NOT NULL AND p_how = 'brave' THEN
    -- A search result is weaker evidence than a source or Daniel: a hand check
    -- decides whether these are one company (Daniel, 20 Oct 2026).
    v_reason := format('website already belongs to company %s: check by hand', v_owner);
    INSERT INTO website_checks (company_id, search_id, outcome, how, domain, note)
    VALUES (v_root, p_search_id, 'needs_review', p_how, p_domain, v_reason);
    RETURN QUERY SELECT v_root, 'set_aside'::text, v_reason;
    RETURN;
  ELSIF v_owner IS NOT NULL THEN
    SELECT * INTO v_merge FROM merge_company(v_root, v_owner, format('both have the website %s', p_domain));
    IF v_merge.outcome <> 'merged' THEN
      RETURN QUERY SELECT v_root, 'set_aside'::text, v_merge.reason;
      RETURN;
    END IF;
    v_root := v_merge.company_id;
    v_outcome := 'merged';
    v_reason := v_merge.reason;
  ELSIF v_old.domain IS NOT NULL THEN
    RETURN QUERY SELECT v_root, 'set_aside'::text,
      format('company %s already has the website %s', v_root, v_old.domain);
    RETURN;
  ELSE
    UPDATE companies c SET domain = p_domain, last_seen_at = now() WHERE c.company_id = v_root;
  END IF;

  INSERT INTO website_checks (company_id, search_id, outcome, how, domain, note)
  VALUES (v_root, p_search_id, 'found', p_how, p_domain, p_note);
  RETURN QUERY SELECT v_root, v_outcome, v_reason;
EXCEPTION
  WHEN check_violation OR not_null_violation OR invalid_text_representation THEN
    RETURN QUERY SELECT v_root, 'set_aside'::text, 'bad value: ' || SQLERRM;
END
$$;


-- ============================================================================
-- 2. current_verdicts: Daniel's verdicts follow merges. A verdict he gave on a
--    company that was later merged counts for its surviving company; his latest
--    across the survivor and its duplicates wins, and still ranks above the
--    model's. The model's verdicts stay with the company they were made on
--    (the survivor is classified on its own website). Same columns as 0002.
-- ============================================================================

CREATE OR REPLACE VIEW current_verdicts WITH (security_invoker = true) AS
WITH human AS (
  SELECT DISTINCT ON (r.survivor, r.profile)
         r.survivor AS company_id, r.profile, r.verdict, r.segment, r.note, r.decided_by, r.decided_at
    FROM (SELECT surviving_company(h.company_id) AS survivor, h.*
            FROM human_verdicts h) r
   ORDER BY r.survivor, r.profile, r.decided_at DESC, r.human_verdict_id DESC
), model AS (
  SELECT DISTINCT ON (m.company_id, m.profile) m.*
    FROM classifications m
   ORDER BY m.company_id, m.profile, m.classified_at DESC, m.classification_id DESC
)
SELECT coalesce(h.company_id, m.company_id)                         AS company_id,
       coalesce(h.profile, m.profile)                               AS profile,
       CASE WHEN h.company_id IS NOT NULL THEN 'human' ELSE 'model' END AS decided_how,
       coalesce(h.verdict, m.verdict)                               AS verdict,
       CASE WHEN h.company_id IS NOT NULL THEN h.segment ELSE m.segment END AS segment,
       CASE WHEN h.company_id IS NULL THEN m.confidence END         AS confidence,
       coalesce(h.decided_by, m.model)                              AS decided_by,
       coalesce(h.decided_at, m.classified_at)                      AS decided_at,
       h.note                                                       AS human_note,
       m.verdict                                                    AS model_verdict,
       m.quote,
       m.page_url,
       m.model
  FROM human h
  FULL JOIN model m ON m.company_id = h.company_id AND m.profile = h.profile
  JOIN companies c ON c.company_id = coalesce(h.company_id, m.company_id)
 WHERE c.merged_into IS NULL;


-- ============================================================================
-- Function rights: only the data login can run them (postgres always can).
-- ============================================================================

REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO leadgen_app;
