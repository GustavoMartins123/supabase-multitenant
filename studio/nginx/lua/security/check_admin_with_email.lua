local email = ngx.var.authelia_email
local groups = ngx.var.authelia_groups or ""
local admin_groups = require("security.admin_groups")
local user_context_headers = require("project_context.user_context_headers")

if not email or email == "" then
    return ngx.exit(ngx.HTTP_UNAUTHORIZED)
end

if not require("security.csrf").enforce() then
    return
end

local _, canonical_groups = user_context_headers.apply(email, groups)
groups = canonical_groups
local is_admin = admin_groups.is_admin(groups)
if not is_admin then
    ngx.log(ngx.WARN, "[ALL-USERS] Access denied - not admin")
    return ngx.exit(ngx.HTTP_FORBIDDEN)
end
