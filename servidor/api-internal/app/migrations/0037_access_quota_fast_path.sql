CREATE OR REPLACE FUNCTION consume_access_quota(p_project uuid, p_slot uuid, p_admin boolean)
RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_catalog AS $$
DECLARE
    v_has_project_policy boolean;
    v_project_quota jsonb;
    v_slot_valid boolean;
    v_has_slot_policy boolean;
    v_slot_quota jsonb;
    v_now timestamptz := now();
    v_day_begin timestamptz;
    v_month_begin timestamptz;
    v_period_begin timestamptz;
    v_period_end timestamptz;
    v_project_kind text;
    v_proj_day_limited boolean;
    v_proj_month_limited boolean;
    v_slot_day_limited boolean;
    v_slot_month_limited boolean;
    v_current_count bigint;
    v_wait_seconds bigint := 0;
    v_free_shard smallint := 1 + pg_backend_pid() % 15;
    v_period_name text;
    v_active_quota jsonb;
    v_scope_id uuid;
    v_scope_kind text;
    v_idx integer;
BEGIN
    SELECT (p.project_id IS NOT NULL),
           p.policy->'request_quota',
           (s.id IS NOT NULL AND s.status = 'active'),
           (sp.slot_id IS NOT NULL),
           sp.policy->'request_quota'
      INTO v_has_project_policy, v_project_quota, v_slot_valid, v_has_slot_policy, v_slot_quota
      FROM (SELECT 1) AS anchor
      LEFT JOIN project_access_policies p ON p.project_id = p_project
      LEFT JOIN project_api_key_slots s ON s.id = p_slot AND s.project_id = p_project
      LEFT JOIN slot_access_policies sp ON sp.slot_id = p_slot;

    IF p_slot IS NOT NULL AND NOT coalesce(v_slot_valid, false) THEN
        RAISE EXCEPTION 'Invalid quota slot';
    END IF;
    IF NOT coalesce(v_has_project_policy, false) THEN
        RAISE EXCEPTION 'Missing project policy';
    END IF;
    IF p_slot IS NOT NULL AND NOT coalesce(v_has_slot_policy, false) THEN
        RAISE EXCEPTION 'Missing slot policy';
    END IF;

    v_day_begin := date_trunc('day', v_now AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
    v_month_begin := date_trunc('month', v_now AT TIME ZONE 'UTC') AT TIME ZONE 'UTC';
    v_project_kind := CASE WHEN p_admin THEN 'admin' ELSE 'project' END;

    v_proj_day_limited := NOT p_admin AND coalesce(v_project_quota->>'period' = 'day', false);
    v_proj_month_limited := NOT p_admin AND coalesce(v_project_quota->>'period' = 'month', false);
    v_slot_day_limited := NOT p_admin AND p_slot IS NOT NULL AND coalesce(v_slot_quota->>'period' = 'day', false);
    v_slot_month_limited := NOT p_admin AND p_slot IS NOT NULL AND coalesce(v_slot_quota->>'period' = 'month', false);

    IF NOT (v_proj_day_limited OR v_proj_month_limited OR v_slot_day_limited OR v_slot_month_limited) THEN
        IF p_slot IS NOT NULL AND NOT p_admin THEN
            INSERT INTO access_quota_usage(project_id, scope_id, scope_type, period, period_start, shard, admitted)
                VALUES
                    (p_project, p_project, 'project', 'day', v_day_begin, v_free_shard, 1),
                    (p_project, p_project, 'project', 'month', v_month_begin, v_free_shard, 1),
                    (p_project, p_slot, 'slot', 'day', v_day_begin, v_free_shard, 1),
                    (p_project, p_slot, 'slot', 'month', v_month_begin, v_free_shard, 1)
                ON CONFLICT (project_id, scope_type, scope_id, period, period_start, shard)
                DO UPDATE SET admitted = access_quota_usage.admitted + 1;
        ELSE
            INSERT INTO access_quota_usage(project_id, scope_id, scope_type, period, period_start, shard, admitted)
                VALUES
                    (p_project, p_project, v_project_kind, 'day', v_day_begin, v_free_shard, 1),
                    (p_project, p_project, v_project_kind, 'month', v_month_begin, v_free_shard, 1)
                ON CONFLICT (project_id, scope_type, scope_id, period, period_start, shard)
                DO UPDATE SET admitted = access_quota_usage.admitted + 1;
        END IF;
        RETURN 0;
    END IF;

    FOR v_idx IN 1..2 LOOP
        IF v_idx = 1 THEN
            v_scope_id := p_project;
            v_scope_kind := 'project';
            v_active_quota := v_project_quota;
        ELSE
            EXIT WHEN p_slot IS NULL;
            v_scope_id := p_slot;
            v_scope_kind := 'slot';
            v_active_quota := v_slot_quota;
        END IF;
        FOREACH v_period_name IN ARRAY ARRAY['day', 'month'] LOOP
            CONTINUE WHEN v_active_quota->>'period' IS DISTINCT FROM v_period_name;
            v_period_begin := CASE WHEN v_period_name = 'day' THEN v_day_begin ELSE v_month_begin END;
            v_period_end := ((v_period_begin AT TIME ZONE 'UTC') + CASE WHEN v_period_name = 'day' THEN interval '1 day' ELSE interval '1 month' END) AT TIME ZONE 'UTC';
            INSERT INTO access_quota_usage(project_id, scope_id, scope_type, period, period_start, shard, admitted)
                VALUES(p_project, v_scope_id, v_scope_kind, v_period_name, v_period_begin, 0, 0)
                ON CONFLICT DO NOTHING;
            PERFORM 1 FROM access_quota_usage
                WHERE project_id = p_project AND scope_id = v_scope_id
                  AND scope_type = v_scope_kind AND period = v_period_name
                  AND period_start = v_period_begin AND shard = 0
                FOR UPDATE;
            SELECT sum(admitted) INTO v_current_count FROM access_quota_usage
                WHERE project_id = p_project AND scope_id = v_scope_id
                  AND scope_type = v_scope_kind AND period = v_period_name
                  AND period_start = v_period_begin;
            IF v_current_count >= (v_active_quota->>'limit')::bigint THEN
                v_wait_seconds := greatest(v_wait_seconds, ceil(extract(epoch FROM v_period_end - v_now))::bigint);
            END IF;
        END LOOP;
    END LOOP;

    IF v_wait_seconds > 0 THEN
        RETURN v_wait_seconds;
    END IF;

    FOR v_idx IN 1..2 LOOP
        IF v_idx = 1 THEN
            v_scope_id := p_project;
            v_scope_kind := 'project';
            v_active_quota := v_project_quota;
        ELSE
            EXIT WHEN p_slot IS NULL;
            v_scope_id := p_slot;
            v_scope_kind := 'slot';
            v_active_quota := v_slot_quota;
        END IF;
        FOREACH v_period_name IN ARRAY ARRAY['day', 'month'] LOOP
            CONTINUE WHEN v_active_quota->>'period' IS DISTINCT FROM v_period_name;
            v_period_begin := CASE WHEN v_period_name = 'day' THEN v_day_begin ELSE v_month_begin END;
            UPDATE access_quota_usage
                SET admitted = admitted + 1
                WHERE project_id = p_project AND scope_id = v_scope_id
                  AND scope_type = v_scope_kind AND period = v_period_name
                  AND period_start = v_period_begin AND shard = 0;
        END LOOP;
    END LOOP;

    INSERT INTO access_quota_usage(project_id, scope_id, scope_type, period, period_start, shard, admitted)
        SELECT p_project, entry.scope_id, entry.scope_kind, entry.period_name, entry.period_begin, v_free_shard, 1
        FROM (
            VALUES
                (p_project, 'project', 'day', v_day_begin, NOT v_proj_day_limited),
                (p_project, 'project', 'month', v_month_begin, NOT v_proj_month_limited),
                (p_slot, 'slot', 'day', v_day_begin, p_slot IS NOT NULL AND NOT v_slot_day_limited),
                (p_slot, 'slot', 'month', v_month_begin, p_slot IS NOT NULL AND NOT v_slot_month_limited)
        ) AS entry(scope_id, scope_kind, period_name, period_begin, is_unlimited)
        WHERE entry.is_unlimited
        ON CONFLICT (project_id, scope_type, scope_id, period, period_start, shard)
        DO UPDATE SET admitted = access_quota_usage.admitted + 1;

    RETURN 0;
END;
$$;
