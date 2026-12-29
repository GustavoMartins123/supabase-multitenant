local resty_lock = require("resty.lock")

local cache = ngx.shared.service_keys

local M = {}

local STATE_LOCK_TTL_SECONDS = 10
local DEFAULT_VERSION_CHECK_TTL_SECONDS = 5

local function configured_version_check_ttl()
    local raw = os.getenv("SERVICE_KEY_VERSION_CHECK_TTL_SECONDS")
    if raw == nil or raw == "" then
        return DEFAULT_VERSION_CHECK_TTL_SECONDS
    end
    local parsed = tonumber(raw)
    if not parsed or parsed < 0 then
        return DEFAULT_VERSION_CHECK_TTL_SECONDS
    end
    return parsed
end

local default_version_check_ttl = configured_version_check_ttl()

local function required_key(project_ref)
    return "service_key:required_version:" .. project_ref
end

local function verified_key(project_ref)
    return "service_key:verified_version:" .. project_ref
end

local function cached_key(project_ref)
    return "service_key:cached_version:" .. project_ref
end

local function value_key(project_ref)
    return "service_key:value:" .. project_ref
end

local function fetch_error_key(project_ref)
    return "service_key:fetch_error:" .. project_ref
end

local function version_error_key(project_ref)
    return "service_key:version_error:" .. project_ref
end

local function resolve_version_ttl(version_ttl)
    if version_ttl == nil then
        return default_version_check_ttl
    end
    local parsed = tonumber(version_ttl)
    if not parsed or parsed < 0 then
        return default_version_check_ttl
    end
    return parsed
end

local function with_lock_key(lock_key, exptime, timeout, step, callback, error_label)
    local lock, new_err = resty_lock:new("service_keys", {
        exptime = exptime,
        timeout = timeout,
        step = step,
        ratio = 2,
        max_step = 0.05,
    })
    if not lock then
        ngx.log(ngx.ERR, "Falha ao criar lock ", error_label, ": ", new_err)
        return nil, "version_lock_failed"
    end

    local elapsed, lock_err = lock:lock(lock_key)
    if not elapsed then
        if lock_err == "timeout" then
            ngx.log(ngx.WARN, "Timeout no lock ", error_label, " para ", lock_key)
            return nil, "version_lock_timeout"
        end
        ngx.log(ngx.ERR, "Falha ao adquirir lock ", error_label, ": ", lock_err)
        return nil, "version_lock_failed"
    end

    local ok, first, second, third, fourth = pcall(callback)
    local unlocked, unlock_err = lock:unlock()
    if not unlocked then
        ngx.log(ngx.WARN, "Falha ao liberar lock ", error_label, ": ", unlock_err)
    end
    if not ok then
        ngx.log(ngx.ERR, "Falha ao atualizar versao da service key: ", first)
        return nil, "version_update_failed"
    end
    return first, second, third, fourth
end

local function with_project_lock(project_ref, callback)
    return with_lock_key(
        "service_key:version_lock:" .. project_ref,
        STATE_LOCK_TTL_SECONDS,
        STATE_LOCK_TTL_SECONDS,
        0.001,
        callback,
        "de versao da service key"
    )
end

function M.version_check_ttl()
    return default_version_check_ttl
end

function M.with_refresh_lock(project_ref, timeout_ms, callback)
    local budget_ms = tonumber(timeout_ms) or 3000
    if budget_ms < 1 then
        budget_ms = 1
    end
    local exptime = math.max(5, math.ceil((budget_ms * 2) / 1000) + 5)
    return with_lock_key(
        "service_key:refresh_lock:" .. project_ref,
        exptime,
        exptime,
        0.005,
        callback,
        "de refresh da service key"
    )
end

function M.has_version_error(project_ref)
    return cache:get(version_error_key(project_ref)) ~= nil
end

function M.mark_version_error(project_ref, ttl)
    local error_ttl = tonumber(ttl) or 2
    if error_ttl > 0 then
        cache:set(version_error_key(project_ref), true, error_ttl)
    end
end

function M.clear_version_error(project_ref)
    cache:delete(version_error_key(project_ref))
end

function M.promote(project_ref, candidate)
    candidate = tonumber(candidate)
    if not candidate or candidate < 1 then
        return nil, "invalid_version"
    end

    return with_project_lock(project_ref, function()
        local key = required_key(project_ref)
        local current = tonumber(cache:get(key)) or 0
        if candidate > current then
            local stored, err = cache:set(key, candidate)
            if not stored then
                error(err or "required_version_store_failed")
            end
            current = candidate
        end
        return current
    end)
end

function M.promote_verified(project_ref, candidate, version_ttl)
    candidate = tonumber(candidate)
    if not candidate or candidate < 1 then
        return nil, "invalid_version"
    end
    local effective_ttl = resolve_version_ttl(version_ttl)

    return with_project_lock(project_ref, function()
        local key = required_key(project_ref)
        local current = tonumber(cache:get(key)) or 0
        if candidate < current then
            cache:delete(verified_key(project_ref))
            return current, nil, false
        end
        if candidate > current then
            local stored, err = cache:set(key, candidate)
            if not stored then
                error(err or "required_version_store_failed")
            end
            current = candidate
        end
        if effective_ttl > 0 then
            local stored, verified_err = cache:set(
                verified_key(project_ref),
                current,
                effective_ttl
            )
            if not stored then
                error(verified_err or "verified_version_store_failed")
            end
        else
            cache:delete(verified_key(project_ref))
        end
        cache:delete(version_error_key(project_ref))
        return current, nil, true
    end)
end

function M.read_verified(project_ref)
    return with_project_lock(project_ref, function()
        local minimum = tonumber(cache:get(required_key(project_ref))) or 0
        local verified = tonumber(cache:get(verified_key(project_ref)))
        local version_fresh = minimum >= 1 and verified ~= nil and verified >= minimum
        local value = cache:get(value_key(project_ref))
        local version = tonumber(cache:get(cached_key(project_ref))) or 0
        if value and version >= minimum then
            if version_fresh then
                return value, "hit", minimum, true
            end
            return nil, "unverified", minimum, false
        end
        if value then
            cache:delete(value_key(project_ref))
            cache:delete(cached_key(project_ref))
            cache:delete(verified_key(project_ref))
            return nil, "stale", minimum, false
        end
        return nil, "miss", minimum, version_fresh
    end)
end

function M.read_cached(project_ref)
    return with_project_lock(project_ref, function()
        local minimum = tonumber(cache:get(required_key(project_ref))) or 0
        local value = cache:get(value_key(project_ref))
        local version = tonumber(cache:get(cached_key(project_ref))) or 0
        if value and version >= minimum then
            return value, "hit", minimum
        end
        if value then
            cache:delete(value_key(project_ref))
            cache:delete(cached_key(project_ref))
            cache:delete(verified_key(project_ref))
            return nil, "stale", minimum
        end
        return nil, "miss", minimum
    end)
end

function M.publish(project_ref, value, version, cache_ttl, version_ttl)
    version = tonumber(version)
    if not version or version < 1 then
        return nil, "invalid_version"
    end
    local effective_version_ttl = resolve_version_ttl(version_ttl)

    return with_project_lock(project_ref, function()
        local minimum = tonumber(cache:get(required_key(project_ref))) or 0
        if version < minimum then
            cache:delete(verified_key(project_ref))
            return false, minimum
        end
        if version > minimum then
            minimum = version
            local promoted, promote_err = cache:set(required_key(project_ref), minimum)
            if not promoted then
                error(promote_err or "required_version_store_failed")
            end
        end

        local value_stored, value_err = cache:set(value_key(project_ref), value, cache_ttl)
        if not value_stored then
            error(value_err or "service_key_store_failed")
        end
        local version_stored, version_err = cache:set(
            cached_key(project_ref),
            version,
            cache_ttl
        )
        if not version_stored then
            cache:delete(value_key(project_ref))
            error(version_err or "cached_version_store_failed")
        end
        if effective_version_ttl > 0 then
            local verified_stored, verified_err = cache:set(
                verified_key(project_ref),
                minimum,
                effective_version_ttl
            )
            if not verified_stored then
                cache:delete(verified_key(project_ref))
                ngx.log(ngx.WARN, "Falha ao registrar versao verificada: ", verified_err)
            end
        else
            cache:delete(verified_key(project_ref))
        end
        cache:delete(fetch_error_key(project_ref))
        cache:delete(version_error_key(project_ref))
        return true, minimum
    end)
end

function M.invalidate(project_ref, version)
    version = tonumber(version)
    if not version or version < 1 then
        return nil, "invalid_version"
    end

    return with_project_lock(project_ref, function()
        local minimum = tonumber(cache:get(required_key(project_ref))) or 0
        if version > minimum then
            minimum = version
            local promoted, promote_err = cache:set(required_key(project_ref), minimum)
            if not promoted then
                error(promote_err or "required_version_store_failed")
            end
        end

        cache:delete(verified_key(project_ref))
        local cached_version = tonumber(cache:get(cached_key(project_ref))) or 0
        if cached_version < minimum then
            cache:delete(value_key(project_ref))
            cache:delete(cached_key(project_ref))
        end
        cache:delete(fetch_error_key(project_ref))
        cache:delete(version_error_key(project_ref))
        return minimum
    end)
end

return M
