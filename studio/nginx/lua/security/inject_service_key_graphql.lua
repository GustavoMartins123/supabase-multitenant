local context = require("security.project_access").enforce_studio()
if type(context) ~= "table" then
    return
end

local key = require("security.studio_administrative_key").load(context)
if not key or key == "" then
    ngx.status = ngx.HTTP_SERVICE_UNAVAILABLE
    ngx.header["Content-Type"] = "application/json; charset=utf-8"
    ngx.say('{"error":"project_service_unavailable"}')
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end

local headers = ngx.req.get_headers()
local authorization = headers["X-GraphQL-Authorization"]
    or headers["x-graphql-authorization"]
    or ("Bearer " .. key)

ngx.req.set_header("apikey", key)
ngx.req.set_header("Authorization", authorization)
require("security.clear_tenant_headers").clear()
