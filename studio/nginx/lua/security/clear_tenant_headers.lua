local M = {}

local TENANT_STRIPPED_HEADERS = {
    -- Studio session cookie and proxy credentials.
    "Cookie",
    "Proxy-Authorization",
    -- Control-plane signed user identity and step-up headers.
    "X-User-Token",
    "X-User-Id",
    "X-User-Groups",
    "X-User-Username",
    "X-User-Display-Name",
    "X-Step-Up-Token",
    -- Authelia forward-auth identity headers.
    "Remote-Groups",
    "Remote-Email",
    "Remote-User",
    "Remote-Name",
    -- Internal gateway HMAC and Studio routing/context headers.
    "X-Internal-Version",
    "X-Internal-Service",
    "X-Internal-Timestamp",
    "X-Internal-Nonce",
    "X-Internal-Signature",
    "X-Studio-Project-Ref",
    "X-Studio-Identity",
    "X-Studio-User-Id",
    "X-Studio-Groups",
    "X-Shared-Token",
    "X-Project-Ref",
}

local TENANT_STRIPPED_PREFIXES = {
    "^remote%-",
    "^x%-user%-",
    "^x%-internal%-",
    "^x%-studio%-",
    "^x%-assistant%-",
    "^x%-identity%-",
}

-- Headers required when Studio nginx proxies to projects-api (e.g. auth-admin)
-- rather than directly to a tenant data-plane service.
local CONTROL_PLANE_AUTH_HEADERS = {
    ["x-user-token"] = true,
    ["x-internal-version"] = true,
    ["x-internal-service"] = true,
    ["x-internal-timestamp"] = true,
    ["x-internal-nonce"] = true,
    ["x-internal-signature"] = true,
}

local STRIPPED_EXACT_LOWER = {}
for _, name in ipairs(TENANT_STRIPPED_HEADERS) do
    STRIPPED_EXACT_LOWER[name:lower()] = true
end

local function clear_one(name)
    if ngx.req.clear_header then
        ngx.req.clear_header(name)
    elseif ngx.req.set_header then
        ngx.req.set_header(name, nil)
    end
end

local function matches_stripped_header(lowered)
    if STRIPPED_EXACT_LOWER[lowered] then
        return true
    end
    for _, prefix in ipairs(TENANT_STRIPPED_PREFIXES) do
        if lowered:match(prefix) then
            return true
        end
    end
    return false
end

function M.clear(opts)
    local preserve_cp_auth = type(opts) == "table" and opts.preserve_control_plane_auth == true
    local cleared = {}

    for _, name in ipairs(TENANT_STRIPPED_HEADERS) do
        local lowered = name:lower()
        if not (preserve_cp_auth and CONTROL_PLANE_AUTH_HEADERS[lowered]) then
            clear_one(name)
            cleared[lowered] = true
        end
    end

    if ngx.req and ngx.req.get_headers then
        local ok, headers = pcall(ngx.req.get_headers, 0, true)
        if ok and type(headers) == "table" then
            for raw_name in pairs(headers) do
                if type(raw_name) == "string" then
                    local lowered = raw_name:lower()
                    if not cleared[lowered]
                        and not (preserve_cp_auth and CONTROL_PLANE_AUTH_HEADERS[lowered])
                        and matches_stripped_header(lowered)
                    then
                        clear_one(raw_name)
                        cleared[lowered] = true
                    end
                end
            end
        end
    end
end

-- Exported for contract tests.
M.TENANT_STRIPPED_HEADERS = TENANT_STRIPPED_HEADERS
M.TENANT_STRIPPED_PREFIXES = TENANT_STRIPPED_PREFIXES
M.CONTROL_PLANE_AUTH_HEADERS = CONTROL_PLANE_AUTH_HEADERS

return M
