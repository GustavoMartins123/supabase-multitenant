require("admin_api.users_method").enforce()
local cjson = require("cjson.safe")
local admin_groups = require("security.admin_groups")
local directory_snapshot = require("admin_api.directory_snapshot")

local snapshot, err = directory_snapshot.read()
if not snapshot then
    ngx.log(ngx.ERR, "[ADMIN-USERS] Canonical directory unavailable: ", err)
    ngx.status = ngx.HTTP_SERVICE_UNAVAILABLE
    ngx.header.content_type = "application/json"
    ngx.say('{"error": "Failed to fetch users"}')
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end

local users = {}
local active_count = 0
local inactive_count = 0
local seen_ids = {}

local function mask_email(email)
    local local_part, domain = tostring(email or ""):match("^([^@]+)@(.+)$")
    if not local_part or not domain then
        return "unknown"
    end

    return local_part:sub(1, 1) .. "***@" .. domain:sub(1, 1) .. "***"
end

for _, entry in ipairs(snapshot.users or {}) do
    local canonical_id = entry.id
    local username = entry.username or ""
    if canonical_id and username ~= "" and not username:match("^__") and not seen_ids[canonical_id] then
        seen_ids[canonical_id] = true
        local groups = table.concat(entry.groups or {}, ",")
        local source = type(entry.source) == "table" and entry.source or {}
        local user = {
            user_uuid = canonical_id,
            username = username,
            display_name = entry.display_name,
            is_active = entry.is_active == true,
            is_admin = admin_groups.is_admin(groups),
            email = source.email or "",
            profile = source.profile,
        }
        local safe_user = {
            id = canonical_id,
            user_uuid = user.user_uuid,
            username = user.username,
            display_name = user.display_name,
            is_active = user.is_active,
            is_admin = user.is_admin == true,
            status = user.is_active and "active" or "inactive",
            email_hint = mask_email(user.email),
            picture_url = type(user.profile) == "table" and user.profile.picture or ""
        }

        table.insert(users, safe_user)

        if user.is_active then
            active_count = active_count + 1
        else
            inactive_count = inactive_count + 1
        end
    end
end

table.sort(users, function(a, b)
    if a.is_active ~= b.is_active then
        return a.is_active
    end
    return a.username < b.username
end)

local response = {
    users = users,
    summary = {
        total = #users,
        active = active_count,
        inactive = inactive_count
    },
    timestamp = os.time()
}

ngx.header.content_type = "application/json"
ngx.say(cjson.encode(response))
