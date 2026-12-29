local cjson = require("utils.json")
local canonical_origin = require("security.canonical_origin")

local function header_value(name)
    if type(ngx.header) ~= "table" then
        return nil
    end
    local value = ngx.header[name]
    if type(value) == "table" then
        value = value[1]
    end
    return value
end

local function is_eligible_response()
    if ngx.status ~= nil and (ngx.status < 200 or ngx.status >= 300) then
        return false
    end
    local content_type = header_value("Content-Type") or header_value("content-type")
    if type(content_type) == "string" and content_type ~= "" then
        local lower = content_type:lower()
        return lower:find("application/json", 1, true) ~= nil
            or lower:find("+json", 1, true) ~= nil
    end
    return true
end

local function rewrite_budget_bytes()
    if ngx.ctx.storage_json_rewrite_budget ~= nil then
        return ngx.ctx.storage_json_rewrite_budget
    end
    local configured = tonumber(os.getenv("STORAGE_JSON_REWRITE_MAX_BYTES") or "")
    if configured and configured >= 1 then
        local budget = math.floor(configured)
        ngx.ctx.storage_json_rewrite_budget = budget
        return budget
    end
    local meminfo = io.open("/proc/meminfo", "rb")
    if not meminfo then
        ngx.ctx.storage_json_rewrite_budget = false
        return nil
    end
    local content = meminfo:read("*a") or ""
    meminfo:close()
    local available_kb = tonumber(content:match("MemAvailable:%s*(%d+)%s*kB"))
    if not available_kb or available_kb <= 0 then
        ngx.ctx.storage_json_rewrite_budget = false
        return nil
    end
    local workers = (ngx.worker and type(ngx.worker.count) == "function" and ngx.worker.count()) or 1
    if workers < 1 then
        workers = 1
    end
    local budget = math.floor((available_kb * 1024) / (workers * 2))
    ngx.ctx.storage_json_rewrite_budget = budget
    return budget
end

local function flush_passthrough(chunks, chunk, reason, mode)
    ngx.log(ngx.WARN, "Streaming storage response without rewrite (", tostring(mode), "): ", reason)
    local buffered = ""
    if chunks and #chunks > 0 then
        buffered = table.concat(chunks)
    end
    ngx.arg[1] = buffered .. (chunk or "")
end

local function first_non_ws_byte(chunks)
    for _, part in ipairs(chunks) do
        local byte = part:match("%S")
        if byte then
            return byte
        end
    end
    return nil
end

local function process_platform_response()
    local mode = ngx.ctx.storage_platform_response_mode
    if not mode or ngx.ctx.storage_platform_response_processed or ngx.ctx.storage_platform_passthrough then
        return false
    end

    if not is_eligible_response() then
        ngx.ctx.storage_platform_passthrough = true
        return true
    end

    local chunk = ngx.arg[1]
    local eof = ngx.arg[2]
    local chunks = ngx.ctx.storage_platform_response_chunks
    local buffered_bytes = ngx.ctx.storage_platform_response_bytes or 0
    if not chunks then
        chunks = {}
        ngx.ctx.storage_platform_response_chunks = chunks
    end
    if chunk and chunk ~= "" then
        local first = first_non_ws_byte(chunks) or chunk:match("%S")
        if first and first ~= "{" then
            ngx.ctx.storage_platform_passthrough = true
            ngx.ctx.storage_platform_response_chunks = nil
            ngx.ctx.storage_platform_response_bytes = nil
            flush_passthrough(chunks, chunk, "payload is not a JSON object", mode)
            return true
        end

        local next_bytes = buffered_bytes + #chunk
        local budget = rewrite_budget_bytes()
        if budget and next_bytes > budget then
            ngx.ctx.storage_platform_passthrough = true
            ngx.ctx.storage_platform_response_chunks = nil
            ngx.ctx.storage_platform_response_bytes = nil
            flush_passthrough(chunks, chunk, "response exceeded memory budget", mode)
            return true
        end

        chunks[#chunks + 1] = chunk
        ngx.ctx.storage_platform_response_bytes = next_bytes
    end

    if not eof then
        ngx.arg[1] = nil
        return true
    end

    ngx.ctx.storage_platform_response_processed = true
    ngx.ctx.storage_platform_response_chunks = nil
    ngx.ctx.storage_platform_response_bytes = nil
    local raw_body = table.concat(chunks)

    -- Erros do Storage API devem atravessar sem alteracao para nao esconder a
    -- causa real de falhas de provider, migration, permissao ou validacao.
    if ngx.status ~= nil and (ngx.status < 200 or ngx.status >= 300) then
        ngx.arg[1] = raw_body
        return true
    end

    local response_data, decode_err = cjson.decode(raw_body)
    if type(response_data) ~= "table" then
        ngx.log(ngx.ERR, "Resposta JSON invalida do Storage API em ", tostring(mode), ": ", tostring(decode_err or ""))
        ngx.arg[1] = raw_body
        return true
    end

    if mode == "unwrap_vector_bucket" then
        if type(response_data.vectorBucket) ~= "table" then
            ngx.log(ngx.ERR, "GetVectorBucket retornou resposta sem vectorBucket")
            ngx.arg[1] = raw_body
            return true
        end

        ngx.arg[1] = cjson.encode(response_data.vectorBucket)
        return true
    end

    ngx.log(ngx.ERR, "Modo de resposta do Storage nao reconhecido: ", tostring(mode))
    ngx.arg[1] = raw_body
    return true
end

local function is_ws(byte)
    return byte == 32 or byte == 9 or byte == 10 or byte == 13
end

local function rewrite_sign_multi_stream(chunk, eof, prefix)
    local state = ngx.ctx.sign_multi_stream_state
    if not state then
        state = {
            phase = "before_array",
            emitted_open = false,
            emitted_count = 0,
            raw_chunks = {},
            raw_bytes = 0,
            item_chunks = {},
            item_bytes = 0,
            brace_depth = 0,
            in_string = false,
            escape = false,
        }
        ngx.ctx.sign_multi_stream_state = state
    end

    local input = chunk or ""
    local budget = rewrite_budget_bytes()
    local out = {}
    local idx = 1
    local len = #input
    local item_start = state.phase == "in_object" and 1 or nil

    local function bail_raw(reason)
        if state.emitted_open then
            ngx.ctx.sign_response_passthrough = true
            ngx.ctx.sign_multi_stream_state = nil
            ngx.log(ngx.ERR, "Streaming sign-multi failed after output started: ", reason)
            ngx.arg[1] = nil
            return ngx.ERROR
        end
        ngx.ctx.sign_response_passthrough = true
        ngx.ctx.sign_multi_stream_state = nil
        local buffered = (state.raw_chunks and #state.raw_chunks > 0)
            and table.concat(state.raw_chunks)
            or ""
        ngx.log(ngx.WARN, "Streaming sign-multi without rewrite: ", reason)
        ngx.arg[1] = buffered .. input
    end

    local function emit_open()
        if not state.emitted_open then
            state.emitted_open = true
            state.raw_chunks = nil
            state.raw_bytes = 0
            out[#out + 1] = "["
        end
    end

    local function flush_item_slice(finish_idx)
        if item_start and finish_idx >= item_start then
            local slice = input:sub(item_start, finish_idx)
            local next_item_bytes = state.item_bytes + #slice
            if budget and next_item_bytes > budget then
                return false, "sign item exceeded memory budget"
            end
            state.item_chunks[#state.item_chunks + 1] = slice
            state.item_bytes = next_item_bytes
            item_start = nil
        end
        return true
    end

    local function finish_item()
        local item_raw = table.concat(state.item_chunks)
        state.item_chunks = {}
        state.item_bytes = 0
        local item = cjson.decode(item_raw)
        if type(item) ~= "table" then
            return false, "invalid sign item JSON"
        end
        local rewritten = {
            path = item.path,
            error = item.error,
            signedUrl = type(item.signedURL) == "string" and (prefix .. ngx.re.gsub(item.signedURL, "^/", "", "jo")) or nil,
        }
        local encoded = cjson.encode(rewritten)
        if not encoded then
            return false, "failed to encode rewritten sign item"
        end
        emit_open()
        if state.emitted_count > 0 then
            out[#out + 1] = ","
        end
        out[#out + 1] = encoded
        state.emitted_count = state.emitted_count + 1
        return true
    end

    while idx <= len do
        local byte = string.byte(input, idx)
        if state.phase == "before_array" then
            if is_ws(byte) then
                idx = idx + 1
            elseif byte == 91 then -- [
                state.phase = "expect_item_or_end"
                idx = idx + 1
            else
                return bail_raw("payload is not a JSON array")
            end
        elseif state.phase == "expect_item_or_end" then
            if is_ws(byte) then
                idx = idx + 1
            elseif byte == 93 then -- ]
                emit_open()
                out[#out + 1] = "]"
                state.phase = "done"
                idx = idx + 1
            elseif byte == 123 then -- {
                state.phase = "in_object"
                state.brace_depth = 1
                state.in_string = false
                state.escape = false
                state.item_chunks = {}
                state.item_bytes = 0
                item_start = idx
                idx = idx + 1
            else
                return bail_raw("unexpected token in sign-multi array")
            end
        elseif state.phase == "expect_comma_or_end" then
            if is_ws(byte) then
                idx = idx + 1
            elseif byte == 44 then -- ,
                state.phase = "expect_item"
                idx = idx + 1
            elseif byte == 93 then -- ]
                emit_open()
                out[#out + 1] = "]"
                state.phase = "done"
                idx = idx + 1
            else
                return bail_raw("expected comma or closing bracket")
            end
        elseif state.phase == "expect_item" then
            if is_ws(byte) then
                idx = idx + 1
            elseif byte == 123 then -- {
                state.phase = "in_object"
                state.brace_depth = 1
                state.in_string = false
                state.escape = false
                state.item_chunks = {}
                state.item_bytes = 0
                item_start = idx
                idx = idx + 1
            else
                return bail_raw("expected object after comma")
            end
        elseif state.phase == "in_object" then
            if state.in_string then
                if state.escape then
                    state.escape = false
                elseif byte == 92 then -- \
                    state.escape = true
                elseif byte == 34 then -- "
                    state.in_string = false
                end
            else
                if byte == 34 then -- "
                    state.in_string = true
                elseif byte == 123 then -- {
                    state.brace_depth = state.brace_depth + 1
                elseif byte == 125 then -- }
                    state.brace_depth = state.brace_depth - 1
                    if state.brace_depth == 0 then
                        local ok_slice, slice_err = flush_item_slice(idx)
                        if not ok_slice then
                            return bail_raw(slice_err)
                        end
                        local ok_item, item_err = finish_item()
                        if not ok_item then
                            return bail_raw(item_err)
                        end
                        state.phase = "expect_comma_or_end"
                    end
                end
            end
            idx = idx + 1
        elseif state.phase == "done" then
            if is_ws(byte) then
                idx = idx + 1
            else
                return bail_raw("trailing content after JSON array")
            end
        end
    end

    if state.phase == "in_object" and item_start then
        local ok_slice, slice_err = flush_item_slice(len)
        if not ok_slice then
            return bail_raw(slice_err)
        end
    end

    if eof then
        if state.phase ~= "done" then
            return bail_raw("incomplete JSON array at EOF")
        end
        ngx.ctx.sign_response_processed = true
        ngx.ctx.sign_multi_stream_state = nil
    elseif not state.emitted_open and input ~= "" then
        local next_raw_bytes = state.raw_bytes + #input
        if budget and next_raw_bytes > budget then
            ngx.ctx.sign_response_passthrough = true
            ngx.ctx.sign_multi_stream_state = nil
            flush_passthrough(state.raw_chunks, input, "response exceeded memory budget", "sign_multi")
            return
        end
        state.raw_chunks[#state.raw_chunks + 1] = input
        state.raw_bytes = next_raw_bytes
    end

    if #out > 0 then
        ngx.arg[1] = table.concat(out)
    else
        ngx.arg[1] = nil
    end
end

if process_platform_response() then
    return
end

if ngx.ctx.process_sign_response and not ngx.ctx.sign_response_processed and not ngx.ctx.sign_response_passthrough then
    if not is_eligible_response() then
        ngx.ctx.sign_response_passthrough = true
        return
    end

    local chunk = ngx.arg[1]
    local eof = ngx.arg[2]
    local context = ngx.ctx.studio_project_context
    local origin = ngx.var.studio_public_origin or ""
    if type(context) ~= "table" or not context.ref or not canonical_origin.is_valid_origin(origin) then
        ngx.log(ngx.ERR, "Contexto do projeto ausente ao montar signed URL")
        ngx.ctx.sign_response_passthrough = true
        return
    end

    local prefix = origin .. "/storage/v1/" .. context.ref .. "/"
    if ngx.ctx.sign_response_mode == "multi" then
        return rewrite_sign_multi_stream(chunk, eof, prefix)
    end

    local chunks = ngx.ctx.response_chunks
    local buffered_bytes = ngx.ctx.response_bytes or 0
    if not chunks then
        chunks = {}
        ngx.ctx.response_chunks = chunks
    end
    if chunk and chunk ~= "" then
        local first = first_non_ws_byte(chunks) or chunk:match("%S")
        if first and first ~= "[" then
            ngx.ctx.sign_response_passthrough = true
            ngx.ctx.response_chunks = nil
            ngx.ctx.response_bytes = nil
            flush_passthrough(chunks, chunk, "payload is not a JSON array", "sign")
            return
        end

        local next_bytes = buffered_bytes + #chunk
        local budget = rewrite_budget_bytes()
        if budget and next_bytes > budget then
            ngx.ctx.sign_response_passthrough = true
            ngx.ctx.response_chunks = nil
            ngx.ctx.response_bytes = nil
            flush_passthrough(chunks, chunk, "response exceeded memory budget", "sign")
            return
        end

        chunks[#chunks + 1] = chunk
        ngx.ctx.response_bytes = next_bytes
    end

    if not eof then
        ngx.arg[1] = nil
        return
    end

    ngx.ctx.sign_response_processed = true
    ngx.ctx.response_chunks = nil
    ngx.ctx.response_bytes = nil
    local raw_body = table.concat(chunks)
    local response_data = cjson.decode(raw_body)

    if type(response_data) ~= "table" or #response_data == 0 then
        ngx.log(ngx.ERR, "signedURL is missing or null")
        ngx.arg[1] = raw_body
        return
    end

    local function absolute(signed_url)
        return prefix .. ngx.re.gsub(signed_url, "^/", "", "jo")
    end

    local first_item = response_data[1]
    if type(first_item) ~= "table" or type(first_item.signedURL) ~= "string" then
        ngx.arg[1] = raw_body
        return
    end

    ngx.arg[1] = cjson.encode({ signedUrl = absolute(first_item.signedURL) })
end
