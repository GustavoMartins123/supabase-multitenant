local path = ngx.var.uri

local function header_value(name)
    local value = ngx.header[name]
    if type(value) == "table" then
        value = value[1]
    end
    return value
end

local function is_json_content_type()
    local content_type = header_value("Content-Type") or header_value("content-type")
    if type(content_type) ~= "string" then
        return false
    end
    local lower = content_type:lower()
    return lower:find("application/json", 1, true) ~= nil
        or lower:find("+json", 1, true) ~= nil
end

local function available_rewrite_budget_bytes()
    local configured = tonumber(os.getenv("STORAGE_JSON_REWRITE_MAX_BYTES") or "")
    if configured and configured >= 1 then
        return math.floor(configured)
    end
    local meminfo = io.open("/proc/meminfo", "rb")
    if not meminfo then
        return nil
    end
    local content = meminfo:read("*a") or ""
    meminfo:close()
    local available_kb = tonumber(content:match("MemAvailable:%s*(%d+)%s*kB"))
    if not available_kb or available_kb <= 0 then
        return nil
    end
    local workers = (ngx.worker and type(ngx.worker.count) == "function" and ngx.worker.count()) or 1
    if workers < 1 then
        workers = 1
    end
    -- Share real available host memory across active workers and halve to leave OS headroom.
    return math.floor((available_kb * 1024) / (workers * 2))
end

local function can_rewrite_response(allow_streaming)
    if ngx.status < 200 or ngx.status >= 300 then
        return false
    end
    if not is_json_content_type() then
        return false
    end
    local content_length = tonumber(header_value("Content-Length") or header_value("content-length") or "")
    local budget = available_rewrite_budget_bytes()
    ngx.ctx.storage_json_rewrite_budget = budget
    if not allow_streaming and content_length and budget and content_length > budget then
        return false
    end
    return true
end

if ngx.ctx.storage_platform_response_mode then
    if can_rewrite_response(false) then
        ngx.header.content_length = nil
    else
        ngx.ctx.storage_platform_passthrough = true
    end
end

if ngx.var.request_method == "POST" and ngx.re.match(path, "/storage/v1/object/sign/") then
    if can_rewrite_response(ngx.ctx.sign_response_mode == "multi") then
        ngx.ctx.process_sign_response = true
        ngx.header.content_length = nil
    else
        ngx.ctx.sign_response_passthrough = true
    end
end
