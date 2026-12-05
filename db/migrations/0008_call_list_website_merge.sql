-- 0008_call_list_website_merge.sql: Brave websites of call-list companies merge (MVP session 2, 11 Nov 2026).
--
-- Search 2999 (10 Nov 2026): 12 public-list companies (NPRI or the ODB) got a Brave website that passed
-- the finder's name check, but the website already belonged to a company on Daniel's call list. Under 0003
-- every one went to a hand check. Call-list rows have no postal code, so they can't be joined to the
-- public record by name and postal code when saved; the website is the first thing they share.
--
-- Daniel, 11 Nov 2026 (narrows the 20 Oct decision in 0003 for this one case): when Brave finds a
-- website for company A, the name check passed, and the website belongs to company B that has a
-- call-list record, A is merged into B the normal way (merge_company: the one with the website
-- survives; Daniel's verdicts follow merges, 0003). Any other Brave website another company has is
-- still set aside for a hand check.
--
-- 1. set_company_website(), third version: the rule above.
-- 2. recheck_website_reviews(search_id): settles earlier hand-check cases the rule now covers, from the
--    website recorded in the check, with no new Brave query. The main pipeline runs it before the
--    website finder.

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
  ELSIF v_owner IS NOT NULL AND p_how = 'brave'
        AND NOT EXISTS (SELECT 1 FROM company_sources cs
                         WHERE surviving_company(cs.company_id) = v_owner AND cs.source = 'call_list') THEN
    -- A search result is weaker evidence than a source or Daniel: a hand check
    -- decides whether these are one company (Daniel, 20 Oct 2026).
    v_reason := format('website already belongs to company %s: check by hand', v_owner);
    INSERT INTO website_checks (company_id, search_id, outcome, how, domain, note)
    VALUES (v_root, p_search_id, 'needs_review', p_how, p_domain, v_reason);
    RETURN QUERY SELECT v_root, 'set_aside'::text, v_reason;
    RETURN;
  ELSIF v_owner IS NOT NULL THEN
    -- A source's website, one entered by hand, or (from 0008) a Brave website whose name check
    -- passed and that a call-list company has: the same company.
    SELECT * INTO v_merge FROM merge_company(v_root, v_owner,
      CASE WHEN p_how = 'brave'
           THEN format('Brave found the website %s for company %s (name check passed); company %s has it '
                       'and is on Daniel''s call list', p_domain, v_root, v_owner)
           ELSE format('both have the website %s', p_domain) END);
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


-- Earlier hand-check cases (needs_review in the last 90 days, the finder's own window) for the
-- companies in this search that still have no website, whose website's owner now has a call-list
-- record: set_company_website() again with the website the check recorded. No Brave query, no spend.
-- Other hand-check cases are left as they are. One row per company it tried.
CREATE FUNCTION recheck_website_reviews(p_search_id bigint)
RETURNS TABLE (company_id bigint, survivor bigint, domain text, outcome text, reason text)
  LANGUAGE plpgsql VOLATILE SECURITY INVOKER
AS $$
#variable_conflict use_column
DECLARE
  r record;
  s record;
BEGIN
  FOR r IN
    SELECT DISTINCT ON (f.cid) f.cid, lc.domain AS site, lc.checked_at
      FROM (SELECT DISTINCT surviving_company(st.company_id) AS cid
              FROM stage_status st
             WHERE st.search_id = p_search_id AND st.state <> 'set_aside') f
      JOIN companies c ON c.company_id = f.cid AND c.domain IS NULL
      JOIN LATERAL (SELECT wc.outcome, wc.domain, wc.checked_at
                      FROM website_checks wc
                     WHERE surviving_company(wc.company_id) = f.cid
                     ORDER BY wc.checked_at DESC, wc.website_check_id DESC
                     LIMIT 1) lc ON true
     WHERE lc.outcome = 'needs_review'
       AND lc.checked_at > now() - interval '90 days'
       AND EXISTS (SELECT 1
                     FROM companies o
                     JOIN company_sources cs ON surviving_company(cs.company_id) = o.company_id
                    WHERE o.domain = lc.domain AND o.merged_into IS NULL AND cs.source = 'call_list')
     ORDER BY f.cid
  LOOP
    SELECT * INTO s FROM set_company_website(r.cid, r.site, 'brave', p_search_id,
      format('from the Brave check of %s, rechecked under 0008: no new query',
             to_char(r.checked_at AT TIME ZONE 'America/Toronto', 'YYYY-MM-DD')));
    RETURN QUERY SELECT r.cid, s.company_id, r.site::text, s.outcome, s.reason;
  END LOOP;
END
$$;

REVOKE ALL ON FUNCTION recheck_website_reviews(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION recheck_website_reviews(bigint) TO leadgen_app;
