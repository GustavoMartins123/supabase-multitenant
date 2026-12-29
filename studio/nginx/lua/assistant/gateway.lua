local cjson = require("cjson.safe")
local internal_hmac = require("security.internal_hmac")
local function reject(status, message)
    ngx.status = status
    ngx.header["Content-Type"] = "application/json"
    ngx.say(cjson.encode({ message = message }))
    return ngx.exit(status)
end
local file = io.open(os.getenv("ASSISTANT_GATEWAY_KEY_FILE"), "rb")
if not file then return reject(503, "Assistant gateway unavailable") end
local secret = file:read("*a"):gsub("%s+$", "")
file:close()
local ok, status = internal_hmac.verify_current_request(secret, "studio-assistant")
if not ok then return reject(status, "Assistant gateway authentication failed") end
local ref, action = ngx.var.uri:match("^/_internal/assistant/([a-z]+)/([a-z]+)$")
if not require("project_context.project_ref_resolver").valid_ref(ref)
    or not ({context=true, schema=true, security=true, rows=true, functions=true, execute=true, sql=true, privileges=true})[action]
    or ngx.var.args and ngx.var.args ~= ""
then return reject(400, "Invalid assistant gateway target") end
local expected_method = (action == "security" or action == "rows" or action == "execute" or action == "sql" or action == "privileges") and "POST" or "GET"
if ngx.req.get_method() ~= expected_method then return reject(405, "Method not allowed") end
local user_token = ngx.req.get_headers()["X-Assistant-User-Token"]
if type(user_token) ~= "string" or #user_token < 50 or #user_token > 4096 then
    return reject(401, "User authorization required")
end
local raw_headers = ngx.req.get_headers(0, true)
local exec_headers = {}
local exec_counts = {}
for header_name, header_value in pairs(raw_headers) do
    local lower = header_name:lower()
    if lower:find("^x%-assistant%-execution%-") then
        exec_counts[lower] = (exec_counts[lower] or 0) + (type(header_value) == "table" and #header_value or 1)
        if type(header_value) == "string" then
            exec_headers[lower] = header_value
        end
        ngx.req.clear_header(header_name)
    end
end
ngx.req.set_header("X-User-Token", user_token)
ngx.req.clear_header("X-Assistant-User-Token")
local target = "/api/projects/" .. ref .. "/assistant/" .. action
local signed = internal_hmac.apply_current_request(os.getenv("STUDIO_GATEWAY_HMAC_SECRET"), "studio-nginx", target)
if not signed then return reject(503, "Assistant gateway signature unavailable") end
if action == "sql" or action == "privileges" then
    local proof = exec_headers["x-assistant-execution-proof"]
    local exec_timestamp = exec_headers["x-assistant-execution-timestamp"]
    local exec_nonce = exec_headers["x-assistant-execution-nonce"]
    if exec_counts["x-assistant-execution-proof"] ~= 1
        or exec_counts["x-assistant-execution-timestamp"] ~= 1
        or exec_counts["x-assistant-execution-nonce"] ~= 1
        or type(proof) ~= "string" or #proof ~= 64 or not proof:match("^[0-9a-f]+$")
        or type(exec_timestamp) ~= "string" or not exec_timestamp:match("^[1-9][0-9]*$")
        or type(exec_nonce) ~= "string" or #exec_nonce < 32 or #exec_nonce > 128 or not exec_nonce:match("^[0-9a-f]+$")
    then
        return reject(403, "Assistant execution proof required")
    end
    ngx.req.set_header("X-Assistant-Execution-Proof", proof)
    ngx.req.set_header("X-Assistant-Execution-Timestamp", exec_timestamp)
    ngx.req.set_header("X-Assistant-Execution-Nonce", exec_nonce)
end
ngx.var.assistant_api_target = target
