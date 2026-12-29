local cjson = require("cjson.safe")
local lyaml = require("lyaml")
local user_identity = require("project_context.user_identity")
local authelia_identifiers = require("admin_api.authelia_identifiers")
local user_store = require("admin_api.authelia_user_store")

local M = {}

local field_limits = {
    display_name = 120,
    given_name = 120,
    family_name = 120,
    middle_name = 120,
    nickname = 120,
    gender = 50,
    birthdate = 10,
    website = 500,
    profile = 500,
    zoneinfo = 100,
    locale = 35,
    phone_number = 50,
    phone_extension = 20,
    street_address = 250,
    locality = 120,
    region = 120,
    postal_code = 40,
    country = 120,
}

local yaml_fields = {
    display_name = "displayname",
    given_name = "given_name",
    family_name = "family_name",
    middle_name = "middle_name",
    nickname = "nickname",
    gender = "gender",
    birthdate = "birthdate",
    website = "website",
    profile = "profile",
    zoneinfo = "zoneinfo",
    locale = "locale",
    phone_number = "phone_number",
    phone_extension = "phone_extension",
}

local address_fields = {
    "street_address",
    "locality",
    "region",
    "postal_code",
    "country",
}

local function trim(value)
    if value == nil or value == cjson.null then
        return ""
    end
    return tostring(value):gsub("^%s+", ""):gsub("%s+$", "")
end

local function find_user(data, email)
    local normalized = user_identity.normalize_email(email or "")
    if normalized == "" then
        return nil, nil, "authenticated email is missing"
    end
    for username, user in pairs(data.users or {}) do
        if type(user) == "table"
            and user_identity.normalize_email(user.email or "") == normalized
        then
            return username, user
        end
    end
    return nil, nil, "user not found in Authelia database"
end

local function lookup_user_id(username, email)
    local normalized = user_identity.normalize_email(email or "")
    local cache = ngx.shared.users_cache
    local cached = cache and cache:get("email:" .. normalized)
    if cached and cached ~= "" then
        return cached
    end
    if type(authelia_identifiers.find_identifier) == "function" then
        local existing = authelia_identifiers.find_identifier(username)
        if existing and existing ~= "" then
            return existing
        end
    end
    return nil
end

local function resolve_user_id(username, email)
    local existing = lookup_user_id(username, email)
    if existing and existing ~= "" then
        return existing
    end
    local generated, _, err = authelia_identifiers.ensure_identifier(username)
    if not generated then
        return nil, err or "opaque identifier unavailable"
    end
    return generated
end

local function group_state(groups)
    local active = false
    local admin = false
    for _, group in ipairs(groups or {}) do
        if group == "active" then
            active = true
        elseif group == "admin" then
            admin = true
        end
    end
    return active, admin
end

local function profile_from_user(username, user_id, user)
    local active_group, admin = group_state(user.groups)
    local address = type(user.address) == "table" and user.address or {}
    local profile = {
        user_id = user_id,
        username = username,
        email = trim(user.email),
        display_name = trim(user.displayname),
        given_name = trim(user.given_name),
        family_name = trim(user.family_name),
        middle_name = trim(user.middle_name),
        nickname = trim(user.nickname),
        picture = trim(user.picture),
        website = trim(user.website),
        profile = trim(user.profile),
        gender = trim(user.gender),
        birthdate = trim(user.birthdate),
        zoneinfo = trim(user.zoneinfo),
        locale = trim(user.locale),
        phone_number = trim(user.phone_number),
        phone_extension = trim(user.phone_extension),
        street_address = trim(address.street_address),
        locality = trim(address.locality),
        region = trim(address.region),
        postal_code = trim(address.postal_code),
        country = trim(address.country),
        groups = user.groups or {},
        is_active = user.disabled ~= true and active_group,
        is_admin = admin,
        created_at = trim(
            type(user.extra) == "table" and user.extra.created_at or ""
        ),
    }
    if profile.display_name == "" then
        profile.display_name = username
    end
    return profile
end

local function cache_profile(profile, only_if_absent)
    local cache = ngx.shared.users_cache
    if not cache or not profile.user_id or profile.user_id == "" then
        return
    end
    local normalized_email = user_identity.normalize_email(profile.email)
    local payload = {
        username = profile.username,
        display_name = profile.display_name,
        email = normalized_email,
        user_uuid = profile.user_id,
        is_active = profile.is_active,
        is_admin = profile.is_admin,
        profile = profile,
    }
    local encoded = cjson.encode(payload)
    if encoded then
        if only_if_absent and type(cache.add) == "function" then
            cache:add(profile.user_id, encoded)
            if normalized_email ~= "" then
                cache:add("email:" .. normalized_email, profile.user_id)
            end
            return
        end
        cache:set(profile.user_id, encoded)
        if normalized_email ~= "" then
            cache:set("email:" .. normalized_email, profile.user_id)
        end
    end
end

local function validate_url(value, field)
    if value == "" then
        return true
    end
    local _, rest = value:match("^(https?)://(.+)$")
    if not rest or rest:find("%s") then
        return nil, field .. " must use an absolute http or https URL"
    end
    local authority = rest:match("^([^/%?#]+)")
    if not authority or authority == "" or authority:find("@", 1, true) then
        return nil, field .. " must use an absolute http or https URL"
    end
    return true
end

local function validate_locale(value)
    if value == "" then
        return true
    end
    if value:sub(1, 1) == "-"
        or value:sub(-1) == "-"
        or value:find("--", 1, true)
    then
        return false
    end
    local index = 0
    for part in value:gmatch("[^%-]+") do
        index = index + 1
        if index == 1 then
            if #part < 2 or #part > 3 or not part:match("^%a+$") then
                return false
            end
        elseif #part < 2 or #part > 8 or not part:match("^%w+$") then
            return false
        end
    end
    return index > 0
end

local function validate_payload(payload)
    if type(payload) ~= "table" then
        return nil, "invalid profile payload"
    end
    if payload.username ~= nil
        or payload.email ~= nil
        or payload.picture ~= nil
    then
        return nil, "username, email and picture are immutable in this endpoint"
    end

    local normalized = {}
    for field, limit in pairs(field_limits) do
        if payload[field] ~= nil then
            local value = trim(payload[field])
            if #value > limit then
                return nil, field .. " exceeds the maximum length"
            end
            normalized[field] = value
        end
    end
    if normalized.display_name ~= nil and normalized.display_name == "" then
        return nil, "display_name is required"
    end

    local ok, err = validate_url(normalized.website or "", "website")
    if not ok then
        return nil, err
    end
    ok, err = validate_url(normalized.profile or "", "profile")
    if not ok then
        return nil, err
    end
    if normalized.birthdate
        and normalized.birthdate ~= ""
        and not normalized.birthdate:match("^%d%d%d%d%-%d%d%-%d%d$")
    then
        return nil, "birthdate must use YYYY-MM-DD"
    end
    if normalized.locale and not validate_locale(normalized.locale) then
        return nil, "locale is invalid"
    end
    if normalized.zoneinfo
        and normalized.zoneinfo ~= ""
        and not normalized.zoneinfo:match("^[%w%+%-%._/]+$")
    then
        return nil, "zoneinfo is invalid"
    end
    return normalized
end

local function copy_address(address)
    if address == lyaml.null then
        return lyaml.null
    end
    if type(address) ~= "table" then
        return nil
    end
    local copy = {}
    for _, field in ipairs(address_fields) do
        copy[field] = address[field]
    end
    return copy
end

local function addresses_equal(left, right)
    if left == lyaml.null and right == lyaml.null then
        return true
    end
    if type(left) ~= "table" or type(right) ~= "table" then
        return left == right
    end
    for _, field in ipairs(address_fields) do
        if left[field] ~= right[field] then
            return false
        end
    end
    return true
end

local function capture_user_fields(user)
    local snapshot = {
        picture = user.picture,
        address = copy_address(user.address),
    }
    for _, yaml_field in pairs(yaml_fields) do
        snapshot[yaml_field] = user[yaml_field]
    end
    return snapshot
end

local function restore_changed_fields(current_user, before_fields, after_fields)
    for _, yaml_field in pairs(yaml_fields) do
        if before_fields[yaml_field] ~= after_fields[yaml_field]
            and current_user[yaml_field] == after_fields[yaml_field]
        then
            current_user[yaml_field] = before_fields[yaml_field]
        end
    end
    if before_fields.picture ~= after_fields.picture
        and current_user.picture == after_fields.picture
    then
        current_user.picture = before_fields.picture
    end
    if not addresses_equal(before_fields.address, after_fields.address)
        and addresses_equal(current_user.address, after_fields.address)
    then
        current_user.address = copy_address(before_fields.address)
    end
end

local function mutate(email, apply, syncer)
    local pre_data, _, pre_err = user_store.load()
    if not pre_data then
        return nil, pre_err
    end
    local pre_username, pre_user, pre_find_err = find_user(pre_data, email)
    if not pre_user then
        return nil, pre_find_err
    end
    -- Resolve or generate the Authelia identifier outside users_database.yml flock.
    local pre_user_id, pre_id_err = resolve_user_id(pre_username, pre_user.email)
    if not pre_user_id then
        return nil, pre_id_err
    end

    local original_snapshot = nil
    local written_snapshot = nil
    local before_fields = nil
    local after_fields = nil
    local committed_username = nil

    local profile, write_err = user_store.with_mutation_lock(function()
        return user_store.with_lock(function()
            local data, original, load_err = user_store.load()
            if not data then
                return nil, load_err
            end

            local username, user, find_err = find_user(data, email)
            if not user then
                return nil, find_err
            end

            local user_id = lookup_user_id(username, user.email)
            if not user_id and username == pre_username then
                user_id = pre_user_id
            end
            if not user_id then
                return nil, "opaque identifier unavailable; retry request"
            end

            local previous = capture_user_fields(user)
            local applied, apply_err = apply(user)
            if not applied then
                return nil, apply_err
            end
            local updated_fields = capture_user_fields(user)

            local next_profile = profile_from_user(username, user_id, user)
            local written, store_err = user_store.write(data)
            if not written then
                return nil, store_err
            end

            original_snapshot = original
            written_snapshot = user_store.read_raw()
            before_fields = previous
            after_fields = updated_fields
            committed_username = username
            return next_profile
        end)
    end)

    if not profile then
        return nil, write_err
    end

    if syncer then
        -- Run backend HTTP sync after releasing all file locks.
        local synced, sync_err = syncer(profile)
        if not synced then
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
                    local current_user = current_data.users and current_data.users[committed_username]
                    if type(current_user) == "table" then
                        restore_changed_fields(current_user, before_fields, after_fields)
                        return user_store.write(current_data)
                    end
                    return true
                end)
            end)
            if not rollback_ok then
                ngx.log(
                    ngx.CRIT,
                    "[USER-PROFILE] rollback failed after sync error: ",
                    rollback_err
                )
                return nil,
                    "profile synchronization failed and Authelia rollback also failed"
            end
            return nil,
                "profile synchronization failed: "
                .. tostring(sync_err or "unknown error")
        end
    end

    -- Refresh cache from the latest locked snapshot so concurrent edits win.
    user_store.with_lock(function()
        local current_data = user_store.load()
        local current_user = current_data and current_data.users and current_data.users[committed_username]
        if type(current_user) == "table" then
            cache_profile(profile_from_user(committed_username, profile.user_id, current_user), false)
        end
        return true
    end)

    return profile
end

function M.get(email)
    -- Read from the atomically replaced YAML file without holding an exclusive
    -- flock; use non-overwriting cache publication so a slow GET never clobbers
    -- a newer mutation already placed in users_cache.
    local data, _, load_err = user_store.load()
    if not data then
        return nil, load_err
    end
    local username, user, find_err = find_user(data, email)
    if not user then
        return nil, find_err
    end
    local user_id, id_err = resolve_user_id(username, user.email)
    if not user_id then
        return nil, id_err
    end
    local profile = profile_from_user(username, user_id, user)
    cache_profile(profile, true)
    return profile
end

function M.update(email, payload, syncer)
    local normalized, validation_err = validate_payload(payload)
    if not normalized then
        return nil, validation_err
    end
    return mutate(email, function(user)
        for field, yaml_field in pairs(yaml_fields) do
            if normalized[field] ~= nil then
                user[yaml_field] = normalized[field]
            end
        end

        local address_changed = false
        local address = type(user.address) == "table" and user.address or {}
        for _, field in ipairs(address_fields) do
            if normalized[field] ~= nil then
                address[field] = normalized[field]
                address_changed = true
            end
        end
        if address_changed then
            local has_value = false
            for _, field in ipairs(address_fields) do
                if trim(address[field]) ~= "" then
                    has_value = true
                    break
                end
            end
            user.address = has_value and address or lyaml.null
        end

        return true
    end, syncer)
end

function M.set_picture(email, picture, syncer)
    local value = trim(picture)
    local ok, err = validate_url(value, "picture")
    if not ok then
        return nil, err
    end
    return mutate(email, function(user)
        user.picture = value
        return true
    end, syncer)
end

function M.cache(profile)
    cache_profile(profile)
end

return M
