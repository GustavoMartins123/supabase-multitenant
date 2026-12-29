local email = ngx.var.authelia_email
if not email or email == "" then
    ngx.log(ngx.ERR, "[AUTH] Not authenticated")
    return ngx.exit(ngx.HTTP_UNAUTHORIZED)
end

if not require("security.csrf").enforce() then
    return
end

local user_context_headers = require("project_context.user_context_headers")
user_context_headers.apply(email, ngx.var.authelia_groups or "")

require("security.projects_api_signer").enforce()
