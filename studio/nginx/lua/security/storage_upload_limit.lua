local cjson = require("cjson.safe")
local _M = {}

local HTTP_LENGTH_REQUIRED = 411

local function header_value(headers, name)
    local value = headers[name]
    if value == nil then
        value = headers[string.lower(name)]
    end
    return value
end

local function parse_non_negative_integer(value)
    if value == nil then
        return nil, nil
    end
    if type(value) == "table" then
        return nil, "ambiguous"
    end
    if type(value) ~= "string" and type(value) ~= "number" then
        return nil, "invalid"
    end
    local trimmed = tostring(value):match("^%s*(.-)%s*$")
    if trimmed == "" or not trimmed:match("^%d+$") then
        return nil, "invalid"
    end

    local parsed = tonumber(trimmed)
    if not parsed or parsed < 0 then
        return nil, "invalid"
    end
    if parsed == math.huge then
        return nil, "overflow"
    end
    if parsed ~= math.floor(parsed) then
        return nil, "invalid"
    end

    return parsed, nil
end

local function parse_positive_integer(value)
    local parsed, err = parse_non_negative_integer(value)
    if err or not parsed or parsed < 1 then
        return nil
    end
    return parsed
end

local function is_resumable_upload_route(uri)
    return uri:find("^/storage/v1/upload/resumable") ~= nil
end

local function is_upload_route(uri)
    if is_resumable_upload_route(uri) then
        return true
    end

    if uri:find("^/storage/v1/object/sign") then
        return false
    end
    if uri:find("^/storage/v1/object/list") then
        return false
    end
    if uri:find("^/storage/v1/object/move") then
        return false
    end

    if uri:find("^/storage/v1/object/") then
        return true
    end

    return false
end

local function reject(status, message, extra)
    ngx.status = status
    ngx.header["Content-Type"] = "application/json"

    local payload = extra or {}
    payload.error = payload.error or message
    payload.message = message

    ngx.say(cjson.encode(payload))
    return ngx.exit(status)
end

local function resolve_upload_size(method, uri, headers)
    local transfer_encoding = header_value(headers, "Transfer-Encoding")
    if transfer_encoding ~= nil and (type(transfer_encoding) ~= "string" or transfer_encoding:match("%S") ~= nil) then
        return nil, HTTP_LENGTH_REQUIRED, "transfer_encoding_forbidden",
            "Transfer-Encoding nao permitido em uploads; informe Content-Length ou Upload-Length"
    end

    local defer_length = header_value(headers, "Upload-Defer-Length")
    if defer_length ~= nil and (type(defer_length) ~= "string" or defer_length:match("%S") ~= nil) then
        return nil, HTTP_LENGTH_REQUIRED, "upload_length_required",
            "Upload-Defer-Length nao e permitido; informe Upload-Length"
    end

    local upload_length, upload_err = parse_non_negative_integer(header_value(headers, "Upload-Length"))
    local content_length, content_err = parse_non_negative_integer(header_value(headers, "Content-Length"))

    if upload_err == "overflow" or content_err == "overflow" then
        return nil, ngx.HTTP_REQUEST_ENTITY_TOO_LARGE, "payload_too_large",
            "Upload excede o FILE_SIZE_LIMIT configurado para este projeto"
    end
    if upload_err or content_err then
        return nil, ngx.HTTP_BAD_REQUEST, "invalid_upload_length",
            "Content-Length ou Upload-Length invalido"
    end

    if is_resumable_upload_route(uri) and method == "POST" then
        if upload_length == nil then
            return nil, HTTP_LENGTH_REQUIRED, "upload_length_required",
                "Upload-Length e obrigatorio para criar upload resumable"
        end
        if content_length ~= nil then
            return math.max(upload_length, content_length)
        end
        return upload_length
    end

    if upload_length ~= nil and content_length ~= nil then
        return math.max(upload_length, content_length)
    end
    local size = upload_length
    if size == nil then
        size = content_length
    end
    if size == nil then
        return nil, HTTP_LENGTH_REQUIRED, "content_length_required",
            "Content-Length ou Upload-Length e obrigatorio para uploads"
    end

    return size
end

function _M.enforce(context)
    local method = ngx.req.get_method()
    if method ~= "POST" and method ~= "PUT" and method ~= "PATCH" then
        return
    end

    local uri = ngx.var.uri or ""
    if not is_upload_route(uri) then
        return
    end

    if type(context) ~= "table" then
        return reject(ngx.HTTP_FORBIDDEN, "Limite de upload do projeto ausente", {
            error = "storage_limit_missing",
        })
    end

    local limit = parse_positive_integer(context.file_size_limit)
    if not limit then
        return reject(ngx.HTTP_FORBIDDEN, "Limite de upload do projeto ausente", {
            error = "storage_limit_missing",
        })
    end

    local request_size, err_status, err_code, err_message = resolve_upload_size(
        method,
        uri,
        ngx.req.get_headers()
    )
    if request_size == nil then
        return reject(err_status, err_message, { error = err_code })
    end

    if request_size <= limit then
        return
    end

    return reject(ngx.HTTP_REQUEST_ENTITY_TOO_LARGE, "Upload excede o FILE_SIZE_LIMIT configurado para este projeto", {
        error = "payload_too_large",
        max_size = limit,
        received_size = request_size,
    })
end

return _M
