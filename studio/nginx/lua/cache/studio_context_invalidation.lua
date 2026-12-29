local M = {}

function M.epoch_key(project_ref)
    return "context_epoch:" .. project_ref
end

function M.current_epoch(context_cache, project_ref)
    if not context_cache then
        return 0
    end
    local value = context_cache:get(M.epoch_key(project_ref))
    local parsed = tonumber(value)
    if not parsed or parsed < 0 or parsed ~= math.floor(parsed) then
        return 0
    end
    return parsed
end

function M.invalidate(project_ref)
    local context_cache = ngx.shared and ngx.shared.studio_context_cache or nil
    if not context_cache then
        return nil, "studio_context_cache_unavailable"
    end
    local prefix = project_ref .. ":"
    local prefix_len = #prefix
    local keys = context_cache:get_keys(0)
    for _, key in ipairs(keys) do
        if type(key) == "string" and key:sub(1, prefix_len) == prefix then
            context_cache:delete(key)
        end
    end
    local epoch, err = context_cache:incr(M.epoch_key(project_ref), 1, 0)
    if not epoch then
        return nil, err or "context_epoch_increment_failed"
    end
    return epoch
end

return M
