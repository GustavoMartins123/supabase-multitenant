CREATE OR REPLACE FUNCTION public.reconcile_access_rate_epoch(p_expected_epoch uuid)
RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    v_new_epoch uuid;
BEGIN
    UPDATE public.access_rate_epoch
       SET epoch = pg_catalog.gen_random_uuid(),
           initialized = true
     WHERE singleton
       AND initialized
       AND epoch = p_expected_epoch
     RETURNING epoch INTO v_new_epoch;
    IF v_new_epoch IS NULL THEN
        RAISE EXCEPTION 'Expected initialized traffic epoch does not match';
    END IF;
    RETURN v_new_epoch;
END;
$$;
REVOKE ALL ON FUNCTION public.reconcile_access_rate_epoch(uuid) FROM PUBLIC;
