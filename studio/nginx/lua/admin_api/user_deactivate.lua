require("admin_api.user_deactivate_check").enforce()
local user_id = ngx.var[1]

local cjson = require("cjson.safe")
local authelia_identifiers = require("admin_api.authelia_identifiers")
local directory_snapshot = require("admin_api.directory_snapshot")
local user_store = require("admin_api.authelia_user_store")
local user_sync = require("admin_api.user_sync")
local cache = ngx.shared.users_cache

local canonical, canonical_err = directory_snapshot.for_id(user_id)
if not canonical then
    if canonical_err == "user absent from canonical directory" then
        ngx.status = ngx.HTTP_NOT_FOUND
        ngx.say('{"error": "User not found"}')
        return ngx.exit(ngx.HTTP_NOT_FOUND)
    end
    ngx.log(ngx.ERR, "[DEACTIVATE] Canonical directory unavailable: ", canonical_err)
    ngx.status = ngx.HTTP_SERVICE_UNAVAILABLE
    ngx.header["Retry-After"] = "1"
    ngx.say('{"error": "User directory unavailable"}')
    return ngx.exit(ngx.HTTP_SERVICE_UNAVAILABLE)
end

local entry = canonical.user
local username = entry.username
local user = {
    username = username,
    display_name = entry.display_name or username,
    user_uuid = entry.id,
    email = type(entry.source) == "table" and entry.source.email or "",
    is_active = entry.is_active == true,
    picture = type(entry.source) == "table" and type(entry.source.profile) == "table" and entry.source.profile.picture or "",
}
local caller_id = ngx.var.auth_user_id or ""

local function copy_list(values)
    local copy = {}
    for index, value in ipairs(values or {}) do
        copy[index] = value
    end
    return copy
end

local function lists_equal(left, right)
    local a = type(left) == "table" and left or {}
    local b = type(right) == "table" and right or {}
    if #a ~= #b then
        return false
    end
    for index = 1, #a do
        if a[index] ~= b[index] then
            return false
        end
    end
    return true
end

local function error_result(status, message)
    return { status = status, payload = { error = message } }
end

local function cache_user()
    local encoded = cjson.encode(user)
    if not encoded then
        return
    end
    cache:set(user_id, encoded)
    if user.user_uuid and user.user_uuid ~= "" then
        cache:set(user.user_uuid, encoded)
    end
end

if not user.user_uuid or user.user_uuid == "" then
    local ensured_user_uuid, _, identifier_err =
        authelia_identifiers.ensure_identifier(username)
    if not ensured_user_uuid then
        local status = tostring(identifier_err or ""):find("busy", 1, true)
            and ngx.HTTP_SERVICE_UNAVAILABLE
            or ngx.HTTP_INTERNAL_SERVER_ERROR
        ngx.status = status
        ngx.header.content_type = "application/json"
        if status == ngx.HTTP_SERVICE_UNAVAILABLE then
            ngx.header["Retry-After"] = "1"
        end
        ngx.say(cjson.encode({ error = "Failed to generate Authelia opaque identifier" }))
        return ngx.exit(status)
    end
    user.user_uuid = ensured_user_uuid
end

local original_snapshot = nil
local written_snapshot = nil
local previous_groups = nil
local written_groups = nil

local write_result, mutation_err = user_store.with_mutation_lock(function()
    return user_store.with_lock(function()
        local yaml_data, original, load_err = user_store.load()
        if not yaml_data then
            ngx.log(ngx.ERR, "[DEACTIVATE] Failed to read YAML: ", load_err)
            return error_result(
                ngx.HTTP_INTERNAL_SERVER_ERROR,
                "Failed to read user database"
            )
        end

        local user_entry = yaml_data.users[username]
        if not user_entry then
            return error_result(ngx.HTTP_NOT_FOUND, "User not found in database")
        end

        user.display_name = user_entry.displayname or username

        local target_is_me = caller_id ~= "" and (
            caller_id == tostring(user.user_uuid or "")
            or caller_id == user_id
        )
        if target_is_me then
            return error_result(
                ngx.HTTP_FORBIDDEN,
                "You cannot deactivate yourself"
            )
        end

        local target_is_admin = false
        local has_inactive = false
        for _, group in ipairs(user_entry.groups or {}) do
            if group == "admin" then
                target_is_admin = true
            elseif group == "inactive" then
                has_inactive = true
            end
        end

        if target_is_admin then
            return error_result(
                ngx.HTTP_FORBIDDEN,
                "Cannot deactivate an admin user"
            )
        end

        if has_inactive then
            user.is_active = false
            cache_user()
            return {
                status = ngx.HTTP_OK,
                payload = { message = "User is already inactive" }
            }
        end

        previous_groups = copy_list(user_entry.groups)
        local new_groups = {}
        for _, group in ipairs(user_entry.groups or {}) do
            if group ~= "active" and group ~= "inactive" then
                table.insert(new_groups, group)
            end
        end
        table.insert(new_groups, "inactive")
        user_entry.groups = new_groups
        written_groups = copy_list(new_groups)

        local written, write_err = user_store.write(yaml_data)
        if not written then
            ngx.log(ngx.ERR, "[DEACTIVATE] Failed to write YAML: ", write_err)
            return error_result(
                ngx.HTTP_INTERNAL_SERVER_ERROR,
                "Failed to update user database"
            )
        end

        original_snapshot = original
        written_snapshot = user_store.read_raw()
        return { committed = true, groups = written_groups }
    end)
end)

local result = write_result
if not result then
    local status = tostring(mutation_err or ""):find("busy", 1, true)
        and ngx.HTTP_SERVICE_UNAVAILABLE
        or ngx.HTTP_INTERNAL_SERVER_ERROR
    result = error_result(status, mutation_err or "Failed to update user database")
elseif result.committed then
    local sync_result, sync_err = user_sync.sync_user({
        id = user.user_uuid,
        username = username,
        display_name = user.display_name,
        groups = result.groups,
        is_active = false
    }, false)

    if sync_err then
        ngx.log(ngx.ERR, "[DEACTIVATE] Failed to sync user with backend: ", sync_err)
        local rollback_ok, rollback_err = user_store.with_mutation_lock(function()
            return user_store.with_lock(function()
                local current_data, current_raw, load_err = user_store.load()
                local original = original_snapshot
                if current_raw == written_snapshot and original then
                    return user_store.restore(original)
                end
                if not current_data then
                    return nil, load_err or "failed to read user database for rollback"
                end
                local current_entry = current_data.users and current_data.users[username]
                if type(current_entry) == "table" and lists_equal(current_entry.groups, written_groups) then
                    current_entry.groups = copy_list(previous_groups)
                    return user_store.write(current_data)
                end
                return true
            end)
        end)
        if not rollback_ok then
            ngx.log(
                ngx.CRIT,
                "[DEACTIVATE] Failed to rollback users database: ",
                rollback_err
            )
            result = error_result(
                ngx.HTTP_INTERNAL_SERVER_ERROR,
                "User synchronization failed and Authelia rollback also failed"
            )
        else
            result = error_result(
                ngx.HTTP_BAD_GATEWAY,
                "User deactivated in Authelia but failed to sync with backend"
            )
        end
    else
        if type(sync_result) == "table" and sync_result.id then
            user.user_uuid = sync_result.id
        end
        user_store.with_lock(function()
            local current_data = user_store.load()
            local current_entry = current_data and current_data.users and current_data.users[username]
            if type(current_entry) ~= "table" then
                return false
            end
            user.display_name = current_entry.displayname or username
            local active_group = false
            local is_admin = false
            for _, group in ipairs(current_entry.groups or {}) do
                if group == "active" then
                    active_group = true
                elseif group == "admin" then
                    is_admin = true
                end
            end
            user.is_active = current_entry.disabled ~= true and active_group
            user.is_admin = is_admin
            user.picture = current_entry.picture or user.picture
            cache_user()
            return true
        end)

        result = {
            status = ngx.HTTP_OK,
            payload = {
                message = "User deactivated successfully",
                user = {
                    id = user.user_uuid or user_id,
                    username = username,
                    display_name = user.display_name,
                    status = "deactivated"
                },
                timestamp = os.time()
            }
        }
    end
end

ngx.status = result.status
ngx.header.content_type = "application/json"
if result.status == ngx.HTTP_SERVICE_UNAVAILABLE then
    ngx.header["Retry-After"] = "1"
end
ngx.say(cjson.encode(result.payload))
return ngx.exit(result.status)
