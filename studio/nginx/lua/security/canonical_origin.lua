local cjson = require("cjson.safe")

local M = {}

local ORIGIN_FILE = "/config/.studio-origin"
local cached_origin = nil
local cached_host = nil
local cached_bare_host = nil
local cached_port = nil

local function parse_origin(raw)
    if type(raw) ~= "string" then
        return nil, nil, nil, "canonical_origin_invalid"
    end
    local origin = raw:gsub("%s+$", "")
    if origin == "" or origin:find("%c") then
        return nil, nil, nil, "canonical_origin_invalid"
    end
    local authority = origin:match("^https://([^/%s@?#\\]+)$")
    if not authority or authority == "" then
        return nil, nil, nil, "canonical_origin_invalid"
    end

    local bare_host, port_str
    local ipv6_host, ipv6_port = authority:match("^%[([0-9a-fA-F:]+)%]:(%d+)$")
    if ipv6_host then
        bare_host = "[" .. ipv6_host:lower() .. "]"
        port_str = ipv6_port
    elseif authority:sub(1, 1) == "[" then
        ipv6_host = authority:match("^%[([0-9a-fA-F:]+)%]$")
        if not ipv6_host then
            return nil, nil, nil, "canonical_origin_invalid"
        end
        bare_host = "[" .. ipv6_host:lower() .. "]"
    else
        local host_part, opt_port = authority:match("^([A-Za-z0-9.-]+):(%d+)$")
        if host_part then
            bare_host = host_part:lower()
            port_str = opt_port
        else
            if not authority:match("^[A-Za-z0-9.-]+$") then
                return nil, nil, nil, "canonical_origin_invalid"
            end
            bare_host = authority:lower()
        end
        if bare_host == ""
            or bare_host:sub(1, 1) == "."
            or bare_host:sub(-1) == "."
            or bare_host:find("..", 1, true)
        then
            return nil, nil, nil, "canonical_origin_invalid"
        end
    end

    local port = 443
    if port_str then
        port = tonumber(port_str)
        if not port or port < 1 or port > 65535 or port ~= math.floor(port) then
            return nil, nil, nil, "canonical_origin_invalid"
        end
    end

    local normalized_host = port == 443 and bare_host or (bare_host .. ":" .. tostring(port))
    return "https://" .. normalized_host, normalized_host, bare_host, port
end

local function load_canonical()
    if cached_origin and cached_host and cached_bare_host and cached_port then
        return cached_origin, cached_host, cached_bare_host, cached_port
    end
    local file = io.open(ORIGIN_FILE, "rb")
    if not file then
        return nil, nil, nil, nil, "canonical_origin_unavailable"
    end
    local raw = file:read("*a")
    file:close()
    local origin, normalized_host, bare_host, port_or_err = parse_origin(raw)
    if not origin then
        return nil, nil, nil, nil, port_or_err
    end
    cached_origin = origin
    cached_host = normalized_host
    cached_bare_host = bare_host
    cached_port = port_or_err
    return cached_origin, cached_host, cached_bare_host, cached_port
end

local function reject(status, code, message)
    ngx.status = status
    ngx.header["Content-Type"] = "application/json; charset=utf-8"
    ngx.header["Cache-Control"] = "no-store"
    ngx.say(cjson.encode({
        error = code,
        message = message,
    }))
    return ngx.exit(status)
end

local function single_header(headers, name)
    if type(headers) ~= "table" then
        return nil
    end
    local value = headers[name]
    if value == nil then
        value = headers[string.lower(name)]
    end
    return value
end

function M.is_valid_origin(value)
    local origin = parse_origin(value)
    return origin ~= nil
end

function M.get()
    local origin, _, _, _, err = load_canonical()
    if not origin then
        return nil, err
    end
    return origin
end

function M.host()
    local _, host, _, _, err = load_canonical()
    if not host then
        return nil, err
    end
    return host
end

function M.matches_host(raw_host)
    if type(raw_host) ~= "string" or raw_host == "" then
        return false
    end
    if raw_host:find("[%s%c/@?#\\]") then
        return false
    end
    local origin, normalized_host, bare_host, port = load_canonical()
    if not origin then
        return false
    end
    local lowered = raw_host:lower()
    if lowered == normalized_host then
        return true
    end
    if port == 443 and lowered == bare_host .. ":443" then
        return true
    end
    return false
end

local ASSISTANT_ACTIONS = {
    context = true,
    schema = true,
    security = true,
    rows = true,
    functions = true,
    execute = true,
    sql = true,
    privileges = true,
}

function M.is_internal_service_request(uri, headers)
    if type(uri) ~= "string" then
        return false
    end
    if uri:find("^/_internal/logflare/.+") then
        return true
    end
    if uri == "/internal/users/directory" then
        return true
    end
    local service_key_ref = uri:match("^/internal/cache/service%-key/([a-z]+)$")
    if service_key_ref and #service_key_ref == 20 then
        return true
    end
    local studio_context_ref = uri:match("^/internal/cache/studio%-context/([a-z]+)$")
    if studio_context_ref and #studio_context_ref == 20 then
        return true
    end
    local assistant_ref, assistant_action = uri:match("^/_internal/assistant/([a-z]+)/([a-z]+)$")
    if assistant_ref and #assistant_ref == 20 and ASSISTANT_ACTIONS[assistant_action] then
        return true
    end
    if uri == "/internal/cache/service-key-metrics" then
        return true
    end
    if uri == "/api/internal/push" and not single_header(headers, "Cookie") then
        return true
    end
    return false
end

function M.enforce_host(allow_internal_service_host)
    if ngx.is_subrequest then
        return true
    end
    local origin, _, _, _, origin_err = load_canonical()
    if not origin then
        return nil, reject(503, origin_err, "Canonical Studio origin unavailable")
    end
    local headers = ngx.req.get_headers()
    local raw_host = single_header(headers, "Host")
    if type(raw_host) ~= "string" or raw_host == "" then
        return nil, reject(421, "canonical_host_mismatch", "Host does not match canonical Studio origin")
    end
    if M.matches_host(raw_host) then
        return origin
    end
    local uri = ngx.var.uri or ""
    if allow_internal_service_host and M.is_internal_service_request(uri, headers) then
        local lowered = raw_host:lower()
        if lowered == "nginx" or lowered == "nginx:443" then
            return origin
        end
    end
    return nil, reject(421, "canonical_host_mismatch", "Host does not match canonical Studio origin")
end

function M.safe_redirect_path(request_uri)
    if type(request_uri) ~= "string" or request_uri == "" then
        return "/"
    end
    if request_uri:sub(1, 1) ~= "/" or request_uri:sub(1, 2) == "//" then
        return "/"
    end
    if request_uri:find("[%c\\]") then
        return "/"
    end
    return request_uri
end

function M.redirect_to_https()
    local origin = M.enforce_host(false)
    if not origin then
        return
    end
    local path = M.safe_redirect_path(ngx.var.request_uri)
    return ngx.redirect(origin .. path, ngx.HTTP_MOVED_PERMANENTLY)
end

return M
