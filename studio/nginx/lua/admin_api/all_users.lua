local cjson = require("cjson.safe")
local directory_snapshot = require("admin_api.directory_snapshot")
local slug = ngx.var.slug

if not slug or slug == "" then
    ngx.log(ngx.ERR, "[ALL-USERS] Slug inválido")
    return ngx.exit(400)
end

local req_headers = ngx.req.get_headers()
local members_res = ngx.location.capture("/_internal_api/projects/" .. slug .. "/members", {
    method = ngx.HTTP_GET,
    headers = {
        ["Remote-Groups"] = req_headers["Remote-Groups"],
        ["X-User-Token"] = req_headers["X-User-Token"],
        ["X-User-Groups"] = req_headers["X-User-Groups"],
        ["X-User-Username"] = req_headers["X-User-Username"],
        ["X-User-Display-Name"] = req_headers["X-User-Display-Name"],
    }
})

if not members_res or members_res.status ~= 200 then
    local upstream_status = members_res and members_res.status or 0
    ngx.log(ngx.ERR, "[ALL-USERS] Failed to fetch members, status: ", upstream_status)
    local status = (upstream_status == ngx.HTTP_SERVICE_UNAVAILABLE or upstream_status == ngx.HTTP_GATEWAY_TIMEOUT)
        and ngx.HTTP_SERVICE_UNAVAILABLE
        or ngx.HTTP_BAD_GATEWAY
    ngx.status = status
    ngx.header.content_type = "application/json"
    ngx.say(cjson.encode({ error = "Failed to fetch project members" }))
    return ngx.exit(status)
end

local current_members = cjson.decode(members_res.body)
if type(current_members) ~= "table" then
    ngx.log(ngx.ERR, "[ALL-USERS] Invalid project members response")
    ngx.status = ngx.HTTP_BAD_GATEWAY
    ngx.header.content_type = "application/json"
    ngx.say(cjson.encode({ error = "Invalid project members response" }))
    return ngx.exit(ngx.HTTP_BAD_GATEWAY)
end

local member_lookup = {}
local admin_users = {}
for _, m in ipairs(current_members) do
    local member_key = type(m) == "table" and m.user_id or nil
    if member_key then
        member_lookup[member_key] = {
            role = m.role,
            is_member = true
        }
        if m.role == "admin" then
            admin_users[member_key] = true
        end
    end
end

local snapshot, snapshot_err = directory_snapshot.read()
if not snapshot then
    ngx.log(ngx.ERR, "[ALL-USERS] Canonical directory unavailable: ", snapshot_err)
    ngx.status = ngx.HTTP_SERVICE_UNAVAILABLE
    ngx.header.content_type = "application/json"
    ngx.say(cjson.encode({ error = "User directory unavailable" }))
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end

local all_users = {}
local members_found = 0
local available_found = 0
local seen_ids = {}

for _, user_data in ipairs(snapshot.users or {}) do
    local canonical_id = user_data.id
    local username = user_data.username or ""
    if canonical_id and username ~= "" and not username:match("^__") then
        local is_current_admin = admin_users[canonical_id] == true
        if not is_current_admin and not seen_ids[canonical_id] then
            seen_ids[canonical_id] = true
            local user_info = {
                user_id = canonical_id,
                display_name = user_data.display_name or "Unknown",
                username = username,
                is_active = user_data.is_active == true,
                status = "available"
            }

            if member_lookup[canonical_id] then
                user_info.status = "member"
                user_info.project_role = member_lookup[canonical_id].role
                members_found = members_found + 1
            else
                available_found = available_found + 1
            end

            table.insert(all_users, user_info)
        end
    end
end

local orphaned_members = {}
for _, member in ipairs(current_members) do
    local is_admin = (type(member) == "table" and member.role == "admin")
    if type(member) == "table" and member.user_id and not is_admin then
        if not seen_ids[member.user_id] then
            table.insert(orphaned_members, {
                user_id = member.user_id,
                display_name = "Unknown User",
                username = "unknown",
                is_active = false,
                status = "member",
                project_role = member.role,
                note = "User not found in directory"
            })
        end
    end
end

for _, orphan in ipairs(orphaned_members) do
    table.insert(all_users, orphan)
end

table.sort(all_users, function(a, b)
    if a.status ~= b.status then
        return a.status == "member"
    end
    return (a.display_name or "") < (b.display_name or "")
end)

local response = {
    project_slug = slug,
    summary = {
        total_users = #all_users,
        current_members = members_found,
        available_users = available_found,
        orphaned_members = #orphaned_members,
        cache_keys = #(snapshot.users or {})
    },
    users = all_users
}

ngx.header.content_type = "application/json"
ngx.say(cjson.encode(response))
