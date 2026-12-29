local cjson = require("cjson.safe")
local canonical_origin = require("security.canonical_origin")
local _M = {}
local cached_origin = nil

local function read_canonical_origin()
    if cached_origin then
        return cached_origin
    end
    local origin, origin_err = canonical_origin.get()
    if not origin then
        return nil, origin_err
    end
    cached_origin = origin
    return origin
end

local function header_value(headers, name)
    local value = headers[name]
    if value == nil then
        value = headers[string.lower(name)]
    end
    return value
end

local function reject(status, code)
    ngx.status = status
    ngx.header["Content-Type"] = "application/json; charset=utf-8"
    ngx.header["Cache-Control"] = "no-store"
    ngx.say(cjson.encode({ error = code }))
    return ngx.exit(status)
end

function _M.enforce()
    if ngx.is_subrequest then
        return true
    end
    local method = ngx.req.get_method()
    if method == "GET" or method == "HEAD" or method == "OPTIONS" then
        return true
    end
    local uri = ngx.var.uri or ""
    if not (uri:find("^/api/") or uri:find("^/storage/v1") or uri:find("^/auth/api/")) then
        return true
    end
    local headers = ngx.req.get_headers()
    -- This endpoint is service-HMAC only and does not authenticate cookies.
    if uri == "/api/internal/push" and not header_value(headers, "Cookie") then
        return true
    end
    local origin, origin_err = read_canonical_origin()
    if not origin then
        return reject(503, origin_err)
    end
    -- Exact origin includes scheme and port. SameSite/CORS are not authorization.
    local request_origin = header_value(headers, "Origin")
    if type(request_origin) ~= "string" or request_origin ~= origin then
        return reject(403, "csrf_origin_denied")
    end
    local fetch_site = header_value(headers, "Sec-Fetch-Site")
    if fetch_site ~= nil and (type(fetch_site) ~= "string" or fetch_site ~= "same-origin") then
        return reject(403, "csrf_fetch_site_denied")
    end
    return true
end

function _M.require_json()
    local raw_media = header_value(ngx.req.get_headers(), "Content-Type")
    if type(raw_media) ~= "string" then
        return reject(415, "json_content_type_required")
    end
    local media = raw_media:lower()
    local base = media:match("^%s*([^;%s]+)")
    if base ~= "application/json" then
        return reject(415, "json_content_type_required")
    end
    return true
end

return _M
