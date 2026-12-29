local cjson = require("cjson.safe")
local http = require("resty.http")
local internal_hmac = require("security.internal_hmac")
local outbound_tls = require("utils.outbound_tls")
local ref_resolver = require("project_context.project_ref_resolver")
local studio_context_invalidation = require("cache.studio_context_invalidation")

local _M = {}

local server_domain = (os.getenv("SERVER_DOMAIN") or ""):gsub("/+$", "")
local server_hostname = string.match(server_domain, "//([^/:]+)")
local service_hmac_secret = os.getenv("STUDIO_GATEWAY_HMAC_SECRET") or ""

local function validate_context(context, ref)
    if type(context) ~= "table" or context.ref ~= ref then
        return nil, "invalid Studio context response"
    end
    if not ref_resolver.valid_ref(context.ref) then
        return nil, "Studio context has an invalid public reference"
    end
    local name = context.technical_name
    if type(name) ~= "string" or #name < 3 or #name > 40
        or not name:match("^[a-z_][a-z0-9_]*$")
    then
        return nil, "Studio context has no canonical technical name"
    end
    if type(context.anon_key) ~= "string" or context.anon_key == "" then
        return nil, "Studio context has no anon key"
    end
    if type(context.project_uuid) ~= "string" or context.project_uuid == "" then
        return nil, "Studio context has no project UUID"
    end
    return context
end

function _M.load(ref, administrative)
    if not ref_resolver.valid_ref(ref) then
        return nil, "invalid public project reference", ngx.HTTP_BAD_REQUEST
    end
    local user_id = ngx.var.auth_user_id or ""
    local user_token = ngx.var.auth_user_token or ""
    if user_id == "" or user_token == "" then
        return nil, "authenticated user context unavailable", ngx.HTTP_UNAUTHORIZED
    end
    if not server_hostname or service_hmac_secret == "" then
        return nil, "Studio context service is not configured", ngx.HTTP_INTERNAL_SERVER_ERROR
    end

    local target = "/api/projects/internal/studio-context/" .. ref
    local access_mode = "member"
    if administrative == "storage" then
        target = target .. "?access=storage"
        access_mode = "storage"
    elseif administrative == "studio" then
        target = target .. "?access=studio"
        access_mode = "studio"
    elseif administrative then
        target = target .. "?access=admin"
        access_mode = "admin"
    end
    local cache_ttl = tonumber(os.getenv("STUDIO_CONTEXT_CACHE_TTL_SECONDS")) or 0
    local shared_cache = cache_ttl > 0 and ngx.shared and ngx.shared.studio_context_cache or nil
    local directory_revision = ngx.ctx and ngx.ctx.directory_revision or ""
    local canonical_groups = ngx.ctx and ngx.ctx.canonical_groups or nil
    local can_cache = shared_cache ~= nil
        and type(directory_revision) == "string"
        and directory_revision ~= ""
        and type(canonical_groups) == "string"
    local epoch_before = can_cache and studio_context_invalidation.current_epoch(shared_cache, ref) or 0
    local cache_key = ref
        .. ":" .. tostring(epoch_before)
        .. ":" .. user_id
        .. ":" .. access_mode
        .. ":" .. directory_revision
        .. ":" .. (canonical_groups or "")
    if can_cache then
        local cached_raw = shared_cache:get(cache_key)
        if type(cached_raw) == "string" and cached_raw ~= "" then
            local cached_decoded = cjson.decode(cached_raw)
            local cached_ctx = validate_context(cached_decoded, ref)
            if cached_ctx then
                return cached_ctx
            end
        end
    end
    local signed_headers, sign_err = internal_hmac.sign_headers(
        service_hmac_secret,
        "studio-nginx",
        "GET",
        target,
        ""
    )
    if not signed_headers then
        return nil, sign_err or "failed to sign Studio context request", ngx.HTTP_INTERNAL_SERVER_ERROR
    end
    signed_headers["Accept"] = "application/json"
    signed_headers["Host"] = server_hostname
    signed_headers["X-User-Token"] = user_token

    local httpc = http.new()
    httpc:set_timeout(2000)
    local response, request_err = httpc:request_uri(
        server_domain .. target,
        outbound_tls.apply_internal(server_domain .. target, {
            method = "GET",
            headers = signed_headers,
            keepalive = true,
        })
    )

    if not response then
        ngx.log(
            ngx.ERR,
            "Studio context service request failed: ",
            request_err or "unknown error"
        )
        return nil, "Studio context service unavailable", ngx.HTTP_SERVICE_UNAVAILABLE
    end
    if response.status < 200 or response.status >= 300 then
        if response.status == ngx.HTTP_FORBIDDEN
            or response.status == ngx.HTTP_NOT_FOUND
        then
            return nil, "Project not found", ngx.HTTP_NOT_FOUND
        end
        if response.status >= 500 then
            ngx.log(
                ngx.ERR,
                "Studio context service returned status ",
                response.status
            )
            return nil, "Studio context service unavailable", ngx.HTTP_SERVICE_UNAVAILABLE
        end
        local problem = cjson.decode(response.body or "") or {}
        return nil, problem.detail or "Project context unavailable", response.status
    end

    local decoded, decode_err = cjson.decode(response.body or "")
    local context, validation_err = validate_context(decoded, ref)
    if not context then
        ngx.log(
            ngx.ERR,
            "Invalid Studio context response: ",
            validation_err or decode_err or "unknown error"
        )
        return nil, "Invalid response from Studio context service", ngx.HTTP_SERVICE_UNAVAILABLE
    end

    if can_cache then
        local epoch_after = studio_context_invalidation.current_epoch(shared_cache, ref)
        if epoch_after == epoch_before then
            shared_cache:safe_set(cache_key, response.body, math.min(cache_ttl, 15))
        end
    end
    return context
end

return _M
