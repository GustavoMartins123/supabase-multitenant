local json = require("utils.json")

local function should_audit(uri)
    return uri:sub(1, 5) == "/api/"
        or uri:sub(1, 10) == "/auth/api/"
        or uri:sub(1, 12) == "/storage/v1/"
        or uri == "/storage/v1"
end

local function format_utc_ts()
    local now = ngx.now()
    local sec = math.floor(now)
    local ms = math.floor((now - sec) * 1000 + 0.5)
    if ms >= 1000 then
        sec = sec + 1
        ms = 0
    end
    return os.date("!%Y-%m-%dT%H:%M:%S", sec) .. string.format(".%03dZ", ms)
end

local function classify_outcome(status)
    if status >= 200 and status < 400 then
        return "success"
    end
    if status == 401 or status == 403 or status == 429 then
        return "denied"
    end
    if status >= 400 and status < 500 then
        return "client_error"
    end
    if status >= 500 then
        return "error"
    end
    return "unknown"
end

local function non_empty(value)
    if type(value) == "string" and value ~= "" then
        return value
    end
    return nil
end

local function safe_var(vars, name)
    if not vars then
        return nil
    end
    local ok, value = pcall(function()
        return vars[name]
    end)
    if ok then
        return non_empty(value)
    end
    return nil
end

local function resolve_request_id(vars)
    local incoming = safe_var(vars, "http_x_request_id")
    if incoming and incoming:match("^[A-Za-z0-9._:-]+$") then
        return incoming
    end
    return safe_var(vars, "request_id") or ngx.null
end

local function resolve_project_ref(vars, ctx, uri)
    if type(ctx) == "table" and non_empty(ctx.studio_request_project_ref) then
        return ctx.studio_request_project_ref
    end
    for _, key in ipairs({ "project_ref", "edge_ref", "content_ref", "s3_keys_ref", "mailer_project", "slug" }) do
        local value = safe_var(vars, key)
        if value then
            return value
        end
    end
    local ref = uri:match("^/api/platform/projects/([a-z][a-z0-9_-]*)/?")
        or uri:match("^/api/platform/pg%-meta/([a-z][a-z0-9_-]*)/?")
        or uri:match("^/api/platform/props/project/([a-z][a-z0-9_-]*)/?")
        or uri:match("^/api/v1/projects/([a-z][a-z0-9_-]*)/?")
        or uri:match("^/storage/v1/([a-z][a-z0-9_-]*)/object/")
    if ref then
        return ref
    end
    local project_segment = uri:match("^/api/projects/([a-zA-Z0-9][a-zA-Z0-9_-]*)/?")
    if project_segment and project_segment ~= "duplicate" and project_segment ~= "internal" then
        return project_segment
    end
    return ngx.null
end

local function resolve_role(vars, ctx, uri)
    if type(ctx) == "table" and non_empty(ctx.canonical_groups) then
        return ctx.canonical_groups
    end
    if uri == "/api/user/me" then
        local is_admin_flag = safe_var(vars, "myrole")
        if is_admin_flag == "true" then
            return "admin"
        elseif is_admin_flag == "false" then
            return "user"
        end
    end
    return ngx.null
end

local function emit_audit_entry()
    local vars = ngx.var
    local uri = safe_var(vars, "uri") or ""
    if not should_audit(uri) then
        return
    end

    local status = tonumber(safe_var(vars, "status")) or 0
    local request_time_s = tonumber(safe_var(vars, "request_time")) or 0
    local request_time_ms = math.floor(request_time_s * 1000000 + 0.5) / 1000
    local ctx = ngx.ctx
    local method = ""
    if ngx.req and type(ngx.req.get_method) == "function" then
        local ok, value = pcall(ngx.req.get_method)
        if ok and type(value) == "string" then
            method = value
        end
    end
    if method == "" then
        method = safe_var(vars, "request_method") or ""
    end

    local actor_id = safe_var(vars, "auth_user_id")
    if not actor_id and uri == "/api/user/me" then
        actor_id = safe_var(vars, "user_id")
    end

    local entry = {
        event = "studio_access",
        ts = format_utc_ts(),
        request_id = resolve_request_id(vars),
        method = method,
        uri = uri,
        status = status,
        outcome = classify_outcome(status),
        actor_id = actor_id or ngx.null,
        role = resolve_role(vars, ctx, uri),
        project_ref = resolve_project_ref(vars, ctx, uri),
        request_time_ms = request_time_ms,
        client_ip = safe_var(vars, "remote_addr") or ngx.null,
    }

    local encoded, err = json.encode(entry)
    if encoded then
        if vars then
            vars.studio_audit_json = encoded
            vars.studio_audit_enabled = "1"
        end
    elseif err then
        ngx.log(ngx.ERR, "studio_access encoding failed: ", err)
    end
end

local ok, err = pcall(emit_audit_entry)
if not ok then
    ngx.log(ngx.ERR, "studio_access audit hook failed: ", err)
end
