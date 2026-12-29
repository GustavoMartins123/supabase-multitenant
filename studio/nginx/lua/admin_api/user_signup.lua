if ngx.var.request_method ~= "POST" then
    ngx.status = ngx.HTTP_METHOD_NOT_ALLOWED
    ngx.say('{"error": "Method not allowed"}')
    return ngx.exit(ngx.HTTP_METHOD_NOT_ALLOWED)
end

require("security.csrf").require_json()
ngx.req.read_body()
local body = ngx.req.get_body_data()
if not body then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say('{"error": "Request body is required"}')
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end

local cjson = require("cjson.safe")
local argon2_password = require("security.argon2_password")
local user_identity = require("project_context.user_identity")
local authelia_identifiers = require("admin_api.authelia_identifiers")
local user_store = require("admin_api.authelia_user_store")
local user_sync = require("admin_api.user_sync")

local user_data = cjson.decode(body)
body = nil
if not user_data then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say('{"error": "Invalid JSON format"}')
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end

local username = user_data.username
local password = user_data.password
local display_name = user_data.display_name
local email = user_data.email
local is_bootstrap_admin = ngx.var.bootstrap_admin == "true"
local installation_token = ngx.req.get_headers()["X-Installation-Token"]
local bootstrap_authorization = require("security.bootstrap_authorization")

if not username or username == "" then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say('{"error": "Username is required"}')
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end
if not password or password == "" then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say('{"error": "Password is required"}')
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end
if not display_name or display_name == "" then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say('{"error": "Display name is required"}')
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end
if not email or email == "" then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say('{"error": "Email is required"}')
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end

local email_pat = "^[%w%._%+%-]+@[%w%._%-]+%.[%a%d]+$"
if not email:match(email_pat) then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say('{"error":"Invalid email format"}')
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end

local normalized_email = user_identity.normalize_email(email)
local min_password_length = is_bootstrap_admin and 12 or 8
if string.len(password) < min_password_length then
    ngx.status = ngx.HTTP_BAD_REQUEST
    ngx.say(cjson.encode({
        error = "Password must have at least " .. tostring(min_password_length) .. " characters"
    }))
    return ngx.exit(ngx.HTTP_BAD_REQUEST)
end

local function generate_argon2_hash(plain_password)
    ngx.log(ngx.INFO, "[CREATE_USER] Generating argon2 hash with Authelia parameters")
    local hash = argon2_password.hash_password(plain_password)
    if not hash then
        return nil
    end
    if not hash:match("^%$argon2id%$v=19%$m=65536,t=3,p=4%$")
        and not hash:match("^%$argon2id%$")
    then
        return nil
    end
    return hash
end

local function is_bootstrap_placeholder(existing_username)
    return existing_username == "__bootstrap_placeholder__"
end

local function users_have_admin(users)
    for existing_username, user_info in pairs(users or {}) do
        if user_info.disabled ~= true and not is_bootstrap_placeholder(existing_username) then
            for _, group in ipairs(user_info.groups or {}) do
                if group == "admin" then
                    return true
                end
            end
        end
    end
    return false
end

local function build_authelia_user(hash, user_email, name, is_admin)
    local lyaml = require("lyaml")
    local groups = { "active" }
    if is_admin then
        table.insert(groups, "admin")
    end
    return {
        middle_name = "",
        email = user_email,
        groups = groups,
        family_name = "",
        nickname = "",
        gender = "",
        birthdate = "",
        website = "",
        profile = "",
        picture = "",
        zoneinfo = "",
        locale = "",
        phone_number = "",
        phone_extension = "",
        disabled = false,
        password = hash,
        extra = {
            created_at = "ts:" .. os.date("!%Y-%m-%dT%H:%M:%SZ")
        },
        given_name = "",
        displayname = name,
        address = lyaml.null
    }
end

local function error_result(status, message)
    return {
        status = status,
        payload = { error = message }
    }
end

local function respond_error(status, message)
    ngx.status = status
    ngx.header.content_type = "application/json"
    ngx.say(cjson.encode({error=message}))
    return ngx.exit(status)
end

local pre_yaml = user_store.load()
if not pre_yaml then
    return respond_error(ngx.HTTP_SERVICE_UNAVAILABLE, "User database unavailable")
end
if is_bootstrap_admin then
    local authorized, proof_err, proof_status = bootstrap_authorization.verify(pre_yaml.users, installation_token)
    if not authorized then return respond_error(proof_status, proof_err) end
end
if pre_yaml and pre_yaml.users then
    local pre_users = pre_yaml.users
    if is_bootstrap_admin and users_have_admin(pre_users) then
        return respond_error(ngx.HTTP_FORBIDDEN, "Initial admin already exists")
    end
    local pre_username_lower = username:lower()
    for existing_user, user_info in pairs(pre_users) do
        if not is_bootstrap_placeholder(existing_user)
            and existing_user:lower() == pre_username_lower
        then
            return respond_error(ngx.HTTP_CONFLICT, "Username already exists")
        end
        if not is_bootstrap_placeholder(existing_user)
            and user_info.email
            and user_info.email:lower() == normalized_email
        then
            return respond_error(ngx.HTTP_CONFLICT, "Email already exists")
        end
    end
end

local password_hash = generate_argon2_hash(password)
user_data.password = nil
password = nil
if not password_hash then
    ngx.status = ngx.HTTP_INTERNAL_SERVER_ERROR
    ngx.say('{"error": "Failed to generate password hash"}')
    return ngx.exit(ngx.HTTP_INTERNAL_SERVER_ERROR)
end

-- Generate the opaque Authelia identifier outside users_database.yml flock
-- so CLI subprocess execution never blocks directory reads or mutations.
local authelia_user_id, _, identifier_err =
    authelia_identifiers.ensure_identifier(username)
if not authelia_user_id then
    ngx.log(
        ngx.ERR,
        "[CREATE_USER] Failed to generate/export Authelia identifier: ",
        identifier_err
    )
    local status = tostring(identifier_err or ""):find("busy", 1, true)
        and ngx.HTTP_SERVICE_UNAVAILABLE
        or ngx.HTTP_INTERNAL_SERVER_ERROR
    return respond_error(status, "Failed to generate Authelia opaque identifier")
end

local new_user_record = build_authelia_user(
    password_hash,
    email,
    display_name,
    is_bootstrap_admin
)

local original_snapshot = nil
local written_snapshot = nil

local write_result, mutation_err = user_store.with_mutation_lock(function()
    return user_store.with_lock(function()
        -- Re-read under lock so validation and persistence always use fresh state.
        local yaml_data, original, load_err = user_store.load()
        if not yaml_data then
            ngx.log(ngx.ERR, "[CREATE_USER] Failed to read YAML: ", load_err)
            return error_result(ngx.HTTP_INTERNAL_SERVER_ERROR, "Failed to read user database")
        end

        if is_bootstrap_admin and users_have_admin(yaml_data.users) then
            return error_result(ngx.HTTP_FORBIDDEN, "Initial admin already exists")
        end
        if is_bootstrap_admin then
            local authorized, proof_err, proof_status = bootstrap_authorization.verify(yaml_data.users, installation_token)
            if not authorized then return error_result(proof_status, proof_err) end
        end

        local username_lower = username:lower()
        for existing_user, user_info in pairs(yaml_data.users) do
            if not is_bootstrap_placeholder(existing_user)
                and existing_user:lower() == username_lower
            then
                return error_result(ngx.HTTP_CONFLICT, "Username already exists")
            end
            if not is_bootstrap_placeholder(existing_user)
                and user_info.email
                and user_info.email:lower() == normalized_email
            then
                return error_result(ngx.HTTP_CONFLICT, "Email already exists")
            end
        end

        if is_bootstrap_admin then
            for existing_user in pairs(yaml_data.users) do
                if is_bootstrap_placeholder(existing_user) then
                    yaml_data.users[existing_user] = nil
                end
            end
        end
        yaml_data.users[username] = new_user_record

        if is_bootstrap_admin then
            local consumed, consume_err = bootstrap_authorization.consume()
            if not consumed then
                ngx.log(ngx.ERR, "Failed to consume installation proof: ", consume_err)
                return error_result(ngx.HTTP_SERVICE_UNAVAILABLE, "Failed to consume installation proof")
            end
        end
        local written, write_err = user_store.write(yaml_data)
        if not written then
            ngx.log(ngx.ERR, "[CREATE_USER] Failed to write YAML: ", write_err)
            return error_result(
                ngx.HTTP_INTERNAL_SERVER_ERROR,
                "Failed to update user database"
            )
        end

        original_snapshot = original
        written_snapshot = user_store.read_raw()
        return { committed = true }
    end)
end)

local result = write_result
if not result then
    ngx.log(ngx.ERR, "[CREATE_USER] Authelia mutation failed: ", mutation_err)
    local status = tostring(mutation_err or ""):find("busy", 1, true)
        and ngx.HTTP_SERVICE_UNAVAILABLE
        or ngx.HTTP_INTERNAL_SERVER_ERROR
    result = error_result(status, mutation_err or "Failed to update user database")
elseif result.committed then
    -- Release all file locks before syncing with the backend over HTTP.
    local sync_result, sync_err = user_sync.sync_user({
        id = authelia_user_id,
        username = username,
        display_name = display_name,
        groups = new_user_record.groups,
        is_active = true,
        source = is_bootstrap_admin and "studio_bootstrap" or "studio_admin"
    }, false)

    if sync_err then
        ngx.log(ngx.ERR, "[CREATE_USER] Failed to sync user with backend: ", sync_err)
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
                local existing = current_data.users and current_data.users[username]
                if type(existing) == "table"
                    and existing.password == password_hash
                    and existing.email == email
                then
                    current_data.users[username] = nil
                    return user_store.write(current_data)
                end
                return true
            end)
        end)
        if not rollback_ok then
            ngx.log(
                ngx.CRIT,
                "[CREATE_USER] Failed to rollback users database after sync error: ",
                rollback_err
            )
            result = error_result(
                ngx.HTTP_INTERNAL_SERVER_ERROR,
                "User synchronization failed and Authelia rollback also failed"
            )
        else
            result = error_result(
                ngx.HTTP_BAD_GATEWAY,
                "User creation rolled back after backend synchronization failed"
            )
        end
    else
        local canonical_id = authelia_user_id
        if type(sync_result) == "table" and sync_result.id then
            canonical_id = sync_result.id
        end

        -- Publish cache from the fresh locked snapshot so concurrent mutations win.
        user_store.with_lock(function()
            local current_data = user_store.load()
            local entry = current_data and current_data.users and current_data.users[username]
            if type(entry) ~= "table" then
                return false
            end
            local is_active = entry.disabled ~= true
            local has_active_group = false
            local is_admin = false
            for _, group in ipairs(entry.groups or {}) do
                if group == "active" then
                    has_active_group = true
                elseif group == "admin" then
                    is_admin = true
                end
            end
            local cache = ngx.shared.users_cache
            local cache_email = user_identity.normalize_email(entry.email or normalized_email)
            local encoded = cjson.encode({
                username = username,
                display_name = entry.displayname or display_name,
                email = cache_email,
                user_uuid = canonical_id,
                is_active = is_active and has_active_group,
                is_admin = is_admin,
                picture = entry.picture or "",
            })
            if encoded then
                cache:set(canonical_id, encoded)
                cache:set("email:" .. cache_email, canonical_id)
            end
            return true
        end)

        result = {
            status = ngx.HTTP_CREATED,
            payload = {
                message = is_bootstrap_admin
                    and "Initial admin created successfully"
                    or "User created successfully",
                user = {
                    id = canonical_id,
                    username = username,
                    display_name = display_name,
                    email = email,
                    status = "active",
                    is_admin = is_bootstrap_admin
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
