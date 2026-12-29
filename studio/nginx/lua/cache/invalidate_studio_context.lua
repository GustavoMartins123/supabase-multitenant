local cjson = require("cjson.safe")
local internal_hmac = require("security.internal_hmac")
local ref_resolver = require("project_context.project_ref_resolver")
local studio_context_invalidation = require("cache.studio_context_invalidation")

if ngx.req.get_method() ~= "POST" then
    return ngx.exit(ngx.HTTP_METHOD_NOT_ALLOWED)
end

local verified, verify_status, verify_err = internal_hmac.verify_current_request(
    os.getenv("PROJECTS_API_HMAC_SECRET") or "",
    "projects-api",
    {
        max_skew = tonumber(os.getenv("INTERNAL_HMAC_MAX_SKEW_SECONDS")) or 60,
    }
)
if not verified then
    ngx.log(
        ngx.WARN,
        "[INTERNAL-HMAC] Studio context invalidation rejected: ",
        verify_err or "unknown"
    )
    return ngx.exit(verify_status or ngx.HTTP_FORBIDDEN)
end

local project_ref = ngx.var.cache_ref
if not ref_resolver.valid_ref(project_ref) then
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end

local epoch, inv_err = studio_context_invalidation.invalidate(project_ref)
if not epoch then
    ngx.log(ngx.ERR, "Falha ao invalidar contexto do Studio: ", inv_err or "unknown")
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end

ngx.header.content_type = "application/json"
ngx.say(cjson.encode({
    invalidated = true,
    project_ref = project_ref,
    context_epoch = epoch,
}))
