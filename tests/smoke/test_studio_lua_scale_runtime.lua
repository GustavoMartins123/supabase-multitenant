local cjson = require("cjson.safe")
local root = "/workspace/studio/nginx/lua"
package.path = root .. "/?.lua;" .. root .. "/?/init.lua;" .. package.path

assert(os.execute("mkdir -p /tmp/lua-scale-test/logs /tmp/lua-scale-test/body /tmp/lua-scale-test/proxy /config && chmod 1777 /config") == true)

local conf = [[
worker_processes 1;
pid /tmp/lua-scale-test/nginx.pid;
error_log /tmp/lua-scale-test/error.log warn;
env SERVER_DOMAIN;
env STUDIO_GATEWAY_HMAC_SECRET;
env STUDIO_SERVICE_KEY_ENCRYPTION_KEY;
env SERVICE_KEY_CACHE_TTL_SECONDS;
env SERVICE_KEY_VERSION_CHECK_TTL_SECONDS;
env SERVICE_KEY_FETCH_ERROR_TTL_SECONDS;
env SERVICE_KEY_HTTP_TIMEOUT_MS;
env SERVICE_KEY_VERIFY_TLS;
env VECTOR_INDEX_LOOKUP_CONCURRENCY;
env STORAGE_JSON_REWRITE_MAX_BYTES;
env ARGON2_MAX_CONCURRENCY;
env ARGON2_WAIT_TIMEOUT_MS;
events { worker_connections 128; }
http {
    access_log off;
    client_body_temp_path /tmp/lua-scale-test/body;
    proxy_temp_path /tmp/lua-scale-test/proxy;
    lua_package_path "/workspace/studio/nginx/lua/?.lua;/workspace/studio/nginx/lua/?/init.lua;;";
    lua_shared_dict service_keys 2m;
    lua_shared_dict service_key_metrics 1m;
    lua_shared_dict users_cache 2m;
    lua_shared_dict avatar_processing 1m;
    server {
        listen 127.0.0.1:19851;
        location = /test/all {
            content_by_lua_block {
                local cjson = require("cjson.safe")
                local root = "/workspace/studio/nginx/lua"
                local results = {}

                local function record(name, fn)
                    local prev_ngx = _G.ngx
                    local ok, err = xpcall(fn, debug.traceback)
                    _G.ngx = prev_ngx
                    results[#results + 1] = { name = name, ok = ok, err = err }
                end

                record("service_key_singleflight_ttl_invalidate_failclosed", function()
                    local sk_version = require("cache.service_key_version")
                    local ref = "abcdefghijklmnopqrst"
                    local calls = { version = 0, enc = 0 }
                    local current_version = 1
                    local outage = false
                    local delay = 0.25

                    package.loaded["resty.fernet"] = {
                        new = function()
                            return {
                                decrypt = function(_, token)
                                    return token:gsub("^enc:", "")
                                end,
                            }
                        end,
                    }
                    package.loaded["security.internal_hmac"] = {
                        sign_headers = function()
                            return { ["X-Internal-Signature"] = "sig" }
                        end,
                    }
                    package.loaded["utils.outbound_tls"] = {
                        apply_internal = function(_, opts) return opts end,
                    }
                    package.loaded["resty.http"] = {
                        new = function()
                            return {
                                set_timeout = function() end,
                                request_uri = function(_, url)
                                    if url:find("/key%-version/") then
                                        calls.version = calls.version + 1
                                        if delay > 0 then ngx.sleep(delay) end
                                        if outage then
                                            return nil, "connection refused"
                                        end
                                        return {
                                            status = 200,
                                            body = cjson.encode({ project_key_version = current_version }),
                                        }
                                    end
                                    if url:find("/enc%-key/") then
                                        calls.enc = calls.enc + 1
                                        if delay > 0 then ngx.sleep(0.05) end
                                        if outage then
                                            return { status = 503, body = "{}" }
                                        end
                                        return {
                                            status = 200,
                                            body = cjson.encode({
                                                enc_service_key = "enc:key-v" .. tostring(current_version),
                                                project_key_version = current_version,
                                            }),
                                        }
                                    end
                                    return { status = 404, body = "{}" }
                                end,
                            }
                        end,
                    }

                    package.loaded["security.get_service_key"] = nil
                    local get_service_key = require("security.get_service_key")

                    -- Concurrent requests during 250ms jitter coalesce into one refresh.
                    local threads = {}
                    for i = 1, 12 do
                        threads[i] = ngx.thread.spawn(function()
                            return get_service_key(ref)
                        end)
                    end
                    for i = 1, 12 do
                        local ok, key = ngx.thread.wait(threads[i])
                        assert(ok and key == "key-v1", "expected key-v1, got " .. tostring(key))
                    end
                    assert(calls.version == 1, "expected 1 version call, got " .. tostring(calls.version))
                    assert(calls.enc == 1, "expected 1 enc-key call, got " .. tostring(calls.enc))

                    -- Cached verified version serves immediately without HTTP calls.
                    delay = 0
                    assert(get_service_key(ref) == "key-v1")
                    assert(calls.version == 1 and calls.enc == 1)

                    -- Invalidation drops verified marker immediately and loads v2.
                    current_version = 2
                    assert(sk_version.invalidate(ref, 2) == 2)
                    assert(get_service_key(ref) == "key-v2")
                    assert(calls.version == 2 and calls.enc == 2)

                    -- Outage after version expiry fails closed without returning stale key-v2.
                    ngx.shared.service_keys:delete("service_key:verified_version:" .. ref)
                    outage = true
                    local failed_first = get_service_key(ref)
                    assert(failed_first == "", "expected empty fail-closed key on outage")
                    local calls_after_first = calls.version
                    local failed_second = get_service_key(ref)
                    assert(failed_second == "", "expected empty fail-closed key on backoff")
                    assert(calls.version == calls_after_first, "expected version error backoff to avoid pile-up")
                end)

                record("vector_platform_worker_pool_keepalive_and_order", function()
                    local inflight = 0
                    local max_inflight = 0
                    local get_index_calls = 0
                    local fail_index = nil

                    package.loaded["utils.outbound_tls"] = {
                        apply_internal = function(_, opts) return opts end,
                    }
                    package.loaded["resty.http"] = {
                        new = function()
                            return {
                                set_timeout = function() end,
                                request_uri = function(_, url, opts)
                                    assert(opts.keepalive == true, "keepalive must be enabled")
                                    assert(opts.keepalive_pool == 4, "expected keepalive_pool=4, got " .. tostring(opts.keepalive_pool))
                                    if url:find("ListIndexes", 1, true) then
                                        local list = {}
                                        for i = 1, 20 do
                                            list[i] = { indexName = i == 20 and fail_index == "missing_name" and "" or ("idx-" .. i) }
                                        end
                                        return {
                                            status = 200,
                                            headers = { ["Content-Type"] = "application/json" },
                                            body = cjson.encode({ indexes = list }),
                                        }
                                    end
                                    local decoded = cjson.decode(opts.body)
                                    get_index_calls = get_index_calls + 1
                                    inflight = inflight + 1
                                    if inflight > max_inflight then max_inflight = inflight end
                                    ngx.sleep(0.02)
                                    inflight = inflight - 1
                                    if fail_index == decoded.indexName then
                                        return {
                                            status = 502,
                                            headers = { ["Content-Type"] = "application/json" },
                                            body = '{"error":"boom"}',
                                        }
                                    end
                                    return {
                                        status = 200,
                                        headers = { ["Content-Type"] = "application/json" },
                                        body = cjson.encode({ index = { indexName = decoded.indexName, dimension = 3 } }),
                                    }
                                end,
                            }
                        end,
                    }

                    local saved_ngx = _G.ngx
                    local captured_status, captured_body
                    local fake_ngx = setmetatable({
                        ctx = {
                            storage_platform_route = "vector_indexes_list",
                            storage_platform_vector_bucket_name = "docs",
                            storage_platform_list_args = { maxResults = 20 },
                            service_key = "test-key",
                        },
                        var = {
                            server_path = "https://10.0.0.10/abcdefghijklmnopqrst",
                            server_hostname = "backend.internal.test",
                        },
                        header = {},
                        say = function(s) captured_body = s end,
                        print = function(s) captured_body = s end,
                        exit = function(code) captured_status = code; return code end,
                    }, { __index = saved_ngx })
                    _G.ngx = fake_ngx

                    package.loaded["proxy_rewrites.storage_vector_platform"] = nil
                    local vector_platform = require("proxy_rewrites.storage_vector_platform")
                    assert(vector_platform.handle() == true)
                    assert(captured_status == 200, "expected 200, got " .. tostring(captured_status))
                    assert(max_inflight <= 4, "expected max_inflight <= 4, got " .. tostring(max_inflight))
                    assert(max_inflight >= 2, "expected concurrent workers, got max_inflight=" .. tostring(max_inflight))
                    local body = cjson.decode(captured_body)
                    assert(#body.indexes == 20)
                    for i = 1, 20 do
                        assert(body.indexes[i].indexName == "idx-" .. i, "order mismatch at " .. i)
                    end

                    -- Invalid indexName at position 20 fails before any GetIndex call.
                    get_index_calls = 0
                    fail_index = "missing_name"
                    captured_status, captured_body = nil, nil
                    assert(vector_platform.handle() == true)
                    assert(captured_status == 502)
                    assert(get_index_calls == 0, "expected 0 GetIndex calls on invalid item")

                    _G.ngx = saved_ngx
                end)

                record("all_users_and_users_list_canonical_and_fail_closed", function()
                    local saved_ngx = _G.ngx
                    local snapshot_data = {
                        revision = "rev1",
                        users = {
                            {
                                id = "11111111-1111-4111-8111-111111111111",
                                username = "admin1",
                                display_name = "Admin One",
                                groups = { "active", "admin" },
                                is_active = true,
                                source = { email = "admin1@example.test", profile = { picture = "https://img/1.webp" } },
                            },
                            {
                                id = "22222222-2222-4222-8222-222222222222",
                                username = "member1",
                                display_name = "Member One",
                                groups = { "active" },
                                is_active = true,
                                source = { email = "member1@example.test", profile = { picture = "" } },
                            },
                        },
                    }
                    package.loaded["admin_api.directory_snapshot"] = {
                        read = function() return snapshot_data end,
                        for_id = function(id)
                            for _, u in ipairs(snapshot_data.users) do
                                if u.id == id then return { user = u, revision = "rev1" } end
                            end
                            return nil, "user absent from canonical directory"
                        end,
                    }
                    package.loaded["admin_api.users_method"] = { enforce = function() end }
                    ngx.shared.users_cache:flush_all()

                    -- all_users returns 502 on upstream 500 instead of marking admins available.
                    for _, case in ipairs({
                        { status = 500, body = "err", expected = 502 },
                        { status = 503, body = "down", expected = 503 },
                        { status = 200, body = "not-json", expected = 502 },
                    }) do
                        local out_status, out_body
                        _G.ngx = setmetatable({
                            var = { slug = "proj" },
                            req = { get_headers = function() return {} end },
                            location = { capture = function() return { status = case.status, body = case.body } end },
                            header = {},
                            say = function(s) out_body = s end,
                            exit = function(code) out_status = code; return code end,
                        }, { __index = saved_ngx })
                        dofile(root .. "/admin_api/all_users.lua")
                        assert(out_status == case.expected, "expected " .. case.expected .. ", got " .. tostring(out_status))
                    end

                    -- all_users succeeds with completely empty users_cache and excludes existing project admin.
                    local out_status, out_body
                    _G.ngx = setmetatable({
                        var = { slug = "proj" },
                        req = { get_headers = function() return {} end },
                        location = {
                            capture = function()
                                return {
                                    status = 200,
                                    body = cjson.encode({
                                        { user_id = "11111111-1111-4111-8111-111111111111", role = "admin" },
                                    }),
                                }
                            end,
                        },
                        header = {},
                        say = function(s) out_body = s end,
                        exit = function(code) out_status = code; return code end,
                    }, { __index = saved_ngx })
                    dofile(root .. "/admin_api/all_users.lua")
                    assert(out_status == nil)
                    local payload = cjson.decode(out_body)
                    assert(#payload.users == 1 and payload.users[1].username == "member1")
                    assert(payload.summary.cache_keys == 2)

                    -- users_list succeeds with completely empty users_cache.
                    out_status, out_body = nil, nil
                    _G.ngx = setmetatable({
                        header = {},
                        say = function(s) out_body = s end,
                        exit = function(code) out_status = code; return code end,
                    }, { __index = saved_ngx })
                    dofile(root .. "/admin_api/users_list.lua")
                    assert(out_status == nil)
                    local listed = cjson.decode(out_body)
                    assert(listed.summary.total == 2)
                    assert(listed.users[1].picture_url == "https://img/1.webp")
                    assert(listed.users[1].is_admin == true)

                    _G.ngx = saved_ngx
                end)

                record("authelia_identifiers_export_uses_atomic_write_fsync", function()
                    local atomic_calls = {}
                    local tmp_written = nil
                    package.loaded["resty.shell"] = {
                        run = function(args)
                            for i, v in ipairs(args) do
                                if v == "--file" then
                                    tmp_written = args[i + 1]
                                    local f = assert(io.open(tmp_written, "wb"))
                                    f:write("identifiers:\n  - username: alice\n    service: openid\n    identifier: 11111111-1111-4111-8111-111111111111\n")
                                    f:close()
                                end
                            end
                            return true, "", "", "exit", 0
                        end,
                    }
                    package.loaded["admin_api.authelia_file_store"] = {
                        with_lock = function(_, cb) return cb() end,
                        chmod = function() return true end,
                        atomic_write = function(path, content, mode)
                            atomic_calls[#atomic_calls + 1] = { path = path, content = content, mode = mode }
                            return true
                        end,
                    }
                    local real_open = io.open
                    io.open = function(path, mode)
                        if path == "/config/ids.yml" then
                            return {
                                read = function() return "identifiers: []\n" end,
                                close = function() end,
                            }
                        end
                        return real_open(path, mode)
                    end

                    package.loaded["admin_api.authelia_identifiers"] = nil
                    local ids = require("admin_api.authelia_identifiers")
                    local ok_ensure, _, err = ids.ensure_identifier("alice")
                    io.open = real_open
                    assert(not ok_ensure and err:find("nao encontrado"), "expected post-export re-read check")
                    assert(#atomic_calls == 1, "expected atomic_write called once")
                    assert(atomic_calls[1].path == "/config/ids.yml")
                    assert(atomic_calls[1].mode == 384)
                    assert(atomic_calls[1].content:find("alice", 1, true))
                    if tmp_written then
                        local leftover = io.open(tmp_written, "rb")
                        assert(not leftover, "temporary export file must be removed")
                    end
                end)

                record("lock_discipline_and_targeted_rollback", function()
                    local yaml_db = "users:\n  alice:\n    displayname: Alice\n    email: alice@example.test\n    groups:\n      - active\n    disabled: false\n    password: $argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA\n    picture: ''\n"
                    local lock_held = false
                    local mutation_lock_held = false
                    local capture_saw_users_lock = nil
                    local capture_saw_mutation_lock = nil
                    local sync_saw_users_lock = nil
                    local sync_saw_mutation_lock = nil
                    local ensure_saw_users_lock = nil
                    local restore_calls = 0
                    local lyaml = require("lyaml")

                    package.loaded["admin_api.authelia_user_store"] = {
                        read_raw = function() return yaml_db end,
                        load = function() return lyaml.load(yaml_db), yaml_db end,
                        write = function(data)
                            yaml_db = lyaml.dump({ data })
                            return true
                        end,
                        restore = function(orig)
                            restore_calls = restore_calls + 1
                            yaml_db = orig
                            return true
                        end,
                        with_lock = function(cb)
                            assert(not lock_held, "re-entrant users_database lock")
                            lock_held = true
                            local ok, a, b, c = pcall(cb)
                            lock_held = false
                            if not ok then error(a) end
                            return a, b, c
                        end,
                        with_mutation_lock = function(cb)
                            assert(not mutation_lock_held, "re-entrant mutation lock")
                            mutation_lock_held = true
                            local ok, a, b, c = pcall(cb)
                            mutation_lock_held = false
                            if not ok then error(a) end
                            return a, b, c
                        end,
                    }
                    package.loaded["admin_api.authelia_identifiers"] = {
                        find_identifier = function(u)
                            if u == "alice" then return "11111111-1111-4111-8111-111111111111" end
                            return nil
                        end,
                        ensure_identifier = function(u)
                            ensure_saw_users_lock = lock_held
                            return "33333333-3333-4333-8333-333333333333", true
                        end,
                    }
                    package.loaded["admin_api.user_sync"] = {
                        sync_user = function()
                            sync_saw_users_lock = lock_held
                            sync_saw_mutation_lock = mutation_lock_held
                            -- Simulate concurrent user creation while HTTP sync is in flight.
                            local concurrent = lyaml.load(yaml_db)
                            concurrent.users.bob = {
                                displayname = "Bob",
                                email = "bob@example.test",
                                groups = { "active" },
                                disabled = false,
                                password = "$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$Ym9i",
                            }
                            yaml_db = lyaml.dump({ concurrent })
                            return nil, "backend timeout"
                        end,
                    }

                    -- Password proxy releases users_database.yml lock before ngx.location.capture.
                    local saved_ngx = _G.ngx
                    _G.ngx = setmetatable({
                        var = { uri = "/auth/api/change-password", args = "" },
                        req = {
                            get_method = function() return "POST" end,
                            get_headers = function() return {} end,
                            read_body = function() end,
                            get_body_data = function() return "{}" end,
                        },
                        location = {
                            capture = function()
                                capture_saw_users_lock = lock_held
                                capture_saw_mutation_lock = mutation_lock_held
                                return { status = 200, header = {}, body = "{}" }
                            end,
                        },
                        header = {},
                        say = function() end,
                        print = function() end,
                        exit = function(code) return code end,
                    }, { __index = saved_ngx })
                    package.loaded["security.csrf"] = {
                        enforce = function() return true end,
                        require_json = function() return true end,
                    }
                    package.loaded["security.internal_hmac"] = {
                        read_current_body = function() return "{}" end,
                    }
                    package.loaded["admin_api.authelia_password_proxy"] = nil
                    local proxy = require("admin_api.authelia_password_proxy")
                    proxy.handle()
                    assert(capture_saw_users_lock == false, "users_database flock must NOT be held during Authelia HTTP capture")
                    assert(capture_saw_mutation_lock == true, "mutation lock must serialize Authelia password requests")
                    _G.ngx = saved_ngx

                    -- user_profile_store.get() reads without lock and does not overwrite newer cache.
                    ngx.shared.users_cache:flush_all()
                    ngx.shared.users_cache:set("11111111-1111-4111-8111-111111111111", '{"display_name":"Newer"}')
                    package.loaded["admin_api.user_profile_store"] = nil
                    local profile_store = require("admin_api.user_profile_store")
                    local orig_with_lock = package.loaded["admin_api.authelia_user_store"].with_lock
                    local get_took_lock = false
                    package.loaded["admin_api.authelia_user_store"].with_lock = function(cb)
                        get_took_lock = true
                        return orig_with_lock(cb)
                    end
                    local p = assert(profile_store.get("alice@example.test"))
                    assert(p.username == "alice" and not get_took_lock, "profile get must not acquire users_database flock")
                    assert(ngx.shared.users_cache:get("11111111-1111-4111-8111-111111111111") == '{"display_name":"Newer"}', "profile get must not clobber newer cache")
                    package.loaded["admin_api.authelia_user_store"].with_lock = orig_with_lock

                    -- user_profile_store.update() releases all locks before HTTP sync and keeps concurrent bob on rollback.
                    local updated, update_err = profile_store.update("alice@example.test", { display_name = "Alice Updated" }, package.loaded["admin_api.user_sync"].sync_user)
                    assert(not updated and update_err:find("synchronization failed"), tostring(update_err))
                    assert(sync_saw_users_lock == false, "users_database flock must NOT be held during profile sync HTTP")
                    assert(sync_saw_mutation_lock == false, "mutation lock must NOT be held during profile sync HTTP")
                    assert(restore_calls == 0, "must perform targeted rollback instead of clobbering concurrent bob")
                    local after_rb = lyaml.load(yaml_db)
                    assert(after_rb.users.alice.displayname == "Alice", "alice display_name must roll back")
                    assert(after_rb.users.bob ~= nil, "concurrent bob must survive rollback")

                    -- user_signup releases locks before ensure_identifier and sync_user.
                    package.loaded["admin_api.directory_snapshot"] = {
                        for_id = function() return nil, "user absent from canonical directory" end,
                    }
                    package.loaded["security.argon2_password"] = {
                        hash_password = function() return "$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$Y2Fyb2w" end,
                    }
                    local signup_status
                    _G.ngx = setmetatable({
                        var = { request_method = "POST", bootstrap_admin = "false" },
                        req = {
                            get_headers = function() return {} end,
                            read_body = function() end,
                            get_body_data = function()
                                return cjson.encode({
                                    username = "carol",
                                    password = "StrongPassword123",
                                    display_name = "Carol",
                                    email = "carol@example.test",
                                })
                            end,
                        },
                        header = {},
                        say = function() end,
                        exit = function(code) signup_status = code; return code end,
                    }, { __index = saved_ngx })
                    yaml_db = "users:\n  alice:\n    displayname: Alice\n    email: alice@example.test\n    groups:\n      - active\n    disabled: false\n    password: $argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aGFzaA\n    picture: ''\n"
                    sync_saw_users_lock = nil
                    ensure_saw_users_lock = nil
                    dofile(root .. "/admin_api/user_signup.lua")
                    assert(signup_status == 502, "expected 502 rollback, got " .. tostring(signup_status))
                    assert(ensure_saw_users_lock == false, "ensure_identifier must run outside users_database flock")
                    assert(sync_saw_users_lock == false, "sync_user must run outside users_database flock")
                    local after_signup_rb = lyaml.load(yaml_db)
                    assert(after_signup_rb.users.carol == nil, "carol must be rolled back")
                    assert(after_signup_rb.users.bob ~= nil, "concurrent bob must survive signup rollback")

                    -- user_activate and user_deactivate succeed on cold users_cache and preserve bob on rollback.
                    ngx.shared.users_cache:flush_all()
                    yaml_db = "users:\n  inactive_u:\n    displayname: Inactive User\n    email: inactive@example.test\n    groups:\n      - inactive\n    disabled: false\n    password: $argon2id$v=19$m=65536,t=3,p=4$c2FsdA$aW5h\n    picture: ''\n"
                    package.loaded["admin_api.directory_snapshot"] = {
                        for_id = function(id)
                            if id == "44444444-4444-4444-8444-444444444444" then
                                return {
                                    user = {
                                        id = id,
                                        username = "inactive_u",
                                        display_name = "Inactive User",
                                        groups = { "inactive" },
                                        is_active = false,
                                        source = { email = "inactive@example.test", profile = { picture = "" } },
                                    },
                                }
                            end
                            return nil, "user absent from canonical directory"
                        end,
                    }
                    sync_saw_users_lock = nil
                    local act_status
                    _G.ngx = setmetatable({
                        var = { request_method = "POST", [1] = "44444444-4444-4444-8444-444444444444" },
                        header = {},
                        say = function() end,
                        exit = function(code) act_status = code; return code end,
                    }, { __index = saved_ngx })
                    dofile(root .. "/admin_api/user_activate.lua")
                    assert(act_status == 502, "expected 502 activate rollback, got " .. tostring(act_status))
                    assert(sync_saw_users_lock == false, "activate must release users_database flock before sync_user")
                    local after_act_rb = lyaml.load(yaml_db)
                    assert(after_act_rb.users.inactive_u.groups[1] == "inactive", "inactive_u groups must roll back")
                    assert(after_act_rb.users.bob ~= nil, "concurrent bob must survive activate rollback")

                    ngx.shared.users_cache:flush_all()
                    yaml_db = "users:\n  active_u:\n    displayname: Active User\n    email: active@example.test\n    groups:\n      - active\n    disabled: false\n    password: $argon2id$v=19$m=65536,t=3,p=4$c2FsdA$YWN0\n    picture: ''\n"
                    package.loaded["admin_api.directory_snapshot"] = {
                        for_id = function(id)
                            if id == "55555555-5555-4555-8555-555555555555" then
                                return {
                                    user = {
                                        id = id,
                                        username = "active_u",
                                        display_name = "Active User",
                                        groups = { "active" },
                                        is_active = true,
                                        source = { email = "active@example.test", profile = { picture = "" } },
                                    },
                                }
                            end
                            return nil, "user absent from canonical directory"
                        end,
                    }
                    sync_saw_users_lock = nil
                    local deact_status
                    _G.ngx = setmetatable({
                        var = { request_method = "POST", auth_user_id = "99999999-9999-4999-8999-999999999999", [1] = "55555555-5555-4555-8555-555555555555" },
                        header = {},
                        say = function() end,
                        exit = function(code) deact_status = code; return code end,
                    }, { __index = saved_ngx })
                    dofile(root .. "/admin_api/user_deactivate.lua")
                    assert(deact_status == 502, "expected 502 deactivate rollback, got " .. tostring(deact_status))
                    assert(sync_saw_users_lock == false, "deactivate must release users_database flock before sync_user")
                    local after_deact_rb = lyaml.load(yaml_db)
                    assert(after_deact_rb.users.active_u.groups[1] == "active", "active_u groups must roll back")
                    assert(after_deact_rb.users.bob ~= nil, "concurrent bob must survive deactivate rollback")

                    _G.ngx = saved_ngx
                end)

                record("argon2_resty_lock_slots_release_on_error", function()
                    package.loaded["ngx.pipe"] = {
                        spawn = function()
                            error("simulated spawn crash")
                        end,
                    }
                    package.loaded["security.argon2_password"] = nil
                    local argon2 = require("security.argon2_password")
                    local res = argon2.hash_password("super-secret-password")
                    assert(res == nil)
                    for slot = 1, 2 do
                        assert(ngx.shared.avatar_processing:get("argon2_slot:" .. slot) == nil, "slot leaked after error: " .. slot)
                    end
                    -- Re-acquiring both slots succeeds cleanly.
                    local resty_lock = require("resty.lock")
                    local l1 = assert(resty_lock:new("avatar_processing", { exptime = 5, timeout = 0 }))
                    local l2 = assert(resty_lock:new("avatar_processing", { exptime = 5, timeout = 0 }))
                    assert(l1:lock("argon2_slot:1") ~= nil)
                    assert(l2:lock("argon2_slot:2") ~= nil)
                    l1:unlock()
                    l2:unlock()
                end)

                record("storage_filters_stream_non_json_oversized_and_sign_multi", function()
                    local saved_ngx = _G.ngx
                    local header_filter = root .. "/proxy_rewrites/storage_header_filter.lua"
                    local body_filter = root .. "/proxy_rewrites/storage_body_filter.lua"

                    -- Non-JSON response bypasses buffering and preserves Content-Length.
                    _G.ngx = setmetatable({
                        status = 200,
                        var = { uri = "/storage/v1/object/sign/bucket/a", request_method = "POST" },
                        ctx = {},
                        header = { ["Content-Type"] = "application/octet-stream", ["Content-Length"] = "999999", content_length = 999999 },
                        arg = { "BINARY", true },
                    }, { __index = saved_ngx })
                    dofile(header_filter)
                    assert(_G.ngx.ctx.sign_response_passthrough == true)
                    assert(_G.ngx.header.content_length == 999999)
                    dofile(body_filter)
                    assert(_G.ngx.arg[1] == "BINARY")

                    -- Non-2xx response bypasses buffering.
                    _G.ngx = setmetatable({
                        status = 404,
                        var = { uri = "/storage/v1/vector/GetVectorBucket", request_method = "POST" },
                        ctx = { storage_platform_response_mode = "unwrap_vector_bucket" },
                        header = { ["Content-Type"] = "application/json", content_length = 50 },
                        arg = { '{"error":"missing"}', true },
                    }, { __index = saved_ngx })
                    dofile(header_filter)
                    assert(_G.ngx.ctx.storage_platform_passthrough == true)
                    assert(_G.ngx.header.content_length == 50)
                    dofile(body_filter)
                    assert(_G.ngx.arg[1] == '{"error":"missing"}')

                    -- Oversized unwrap_vector_bucket flushes buffered chunks intact when exceeding budget (128 bytes).
                    local chunks_out = {}
                    local ctx = { storage_platform_response_mode = "unwrap_vector_bucket" }
                    local parts = {
                        '{"vectorBucket":{"vectorBucketName":"',
                        string.rep("a", 150),
                        '"}}',
                    }
                    for i, part in ipairs(parts) do
                        _G.ngx = setmetatable({
                            status = 200,
                            var = { uri = "/storage/v1/vector/GetVectorBucket", request_method = "POST" },
                            ctx = ctx,
                            header = { ["Content-Type"] = "application/json" },
                            arg = { part, i == #parts },
                        }, { __index = saved_ngx })
                        dofile(body_filter)
                        if _G.ngx.arg[1] then chunks_out[#chunks_out + 1] = _G.ngx.arg[1] end
                    end
                    assert(ctx.storage_platform_passthrough == true)
                    assert(table.concat(chunks_out) == table.concat(parts), "flushed passthrough dropped bytes")

                    -- Mismatched first non-whitespace byte flushes without buffering further.
                    chunks_out = {}
                    ctx = { storage_platform_response_mode = "unwrap_vector_bucket" }
                    parts = { "   ", "<html>oops</html>" }
                    for i, part in ipairs(parts) do
                        _G.ngx = setmetatable({
                            status = 200,
                            var = { uri = "/storage/v1/vector/GetVectorBucket", request_method = "POST" },
                            ctx = ctx,
                            header = { ["Content-Type"] = "application/json" },
                            arg = { part, i == #parts },
                        }, { __index = saved_ngx })
                        dofile(body_filter)
                        if _G.ngx.arg[1] then chunks_out[#chunks_out + 1] = _G.ngx.arg[1] end
                    end
                    assert(ctx.storage_platform_passthrough == true)
                    assert(table.concat(chunks_out) == "   <html>oops</html>")

                    -- sign-multi streams items individually through both header and body filters
                    -- even when total Content-Length exceeds 128-byte budget, and omits null signedURL.
                    chunks_out = {}
                    ctx = {
                        sign_response_mode = "multi",
                        studio_project_context = { ref = "abcdefghijklmnopqrst" },
                    }
                    local multi_payload = cjson.encode({
                        { path = "b/one.txt", signedURL = "/object/sign/b/one.txt?t=1" },
                        { path = 'b/two"quote.txt', signedURL = "/object/sign/b/two.txt?t=2" },
                        { path = "b/three.txt", error = "not_found", signedURL = cjson.null },
                        { path = "b/four.txt", signedURL = "/object/sign/b/four.txt?t=4" },
                    })
                    assert(#multi_payload > 200)
                    _G.ngx = setmetatable({
                        status = 200,
                        var = {
                            uri = "/storage/v1/object/sign/b",
                            request_method = "POST",
                            studio_public_origin = "https://studio.example.test:9091",
                        },
                        ctx = ctx,
                        header = {
                            ["Content-Type"] = "application/json",
                            ["Content-Length"] = tostring(#multi_payload),
                            content_length = #multi_payload,
                        },
                    }, { __index = saved_ngx })
                    dofile(header_filter)
                    assert(ctx.process_sign_response == true, "header filter must allow streaming sign-multi")
                    assert(not ctx.sign_response_passthrough, "header filter must not bypass streaming sign-multi")
                    assert(_G.ngx.header.content_length == nil, "header filter must clear content_length for streaming sign-multi")
                    for i = 1, #multi_payload, 7 do
                        local slice = multi_payload:sub(i, i + 6)
                        local is_eof = (i + 6) >= #multi_payload
                        _G.ngx = setmetatable({
                            status = 200,
                            var = { studio_public_origin = "https://studio.example.test:9091" },
                            ctx = ctx,
                            header = { ["Content-Type"] = "application/json" },
                            arg = { slice, is_eof },
                        }, { __index = saved_ngx })
                        dofile(body_filter)
                        if _G.ngx.arg[1] then chunks_out[#chunks_out + 1] = _G.ngx.arg[1] end
                    end
                    local streamed = cjson.decode(table.concat(chunks_out))
                    assert(type(streamed) == "table" and #streamed == 4, "expected 4 streamed items, got: " .. table.concat(chunks_out))
                    assert(streamed[1].signedUrl == "https://studio.example.test:9091/storage/v1/abcdefghijklmnopqrst/object/sign/b/one.txt?t=1")
                    assert(streamed[2].path == 'b/two"quote.txt')
                    assert(streamed[3].error == "not_found" and streamed[3].signedUrl == nil)

                    -- Empty EOF chunk after incomplete buffered sign-multi JSON must preserve buffered bytes.
                    for _, seq in ipairs({
                        { { "[", false }, { '{"path":"a"', false }, { "", true } },
                        { { '[{"path":"a"', false }, { "", true } },
                    }) do
                        chunks_out = {}
                        ctx = {
                            process_sign_response = true,
                            sign_response_mode = "multi",
                            studio_project_context = { ref = "abcdefghijklmnopqrst" },
                        }
                        for _, item in ipairs(seq) do
                            _G.ngx = setmetatable({
                                status = 200,
                                var = { studio_public_origin = "https://studio.example.test:9091" },
                                ctx = ctx,
                                header = { ["Content-Type"] = "application/json" },
                                arg = { item[1], item[2] },
                            }, { __index = saved_ngx })
                            dofile(body_filter)
                            if _G.ngx.arg[1] then chunks_out[#chunks_out + 1] = _G.ngx.arg[1] end
                        end
                        assert(ctx.sign_response_passthrough == true)
                        assert(table.concat(chunks_out) == '[{"path":"a"', "empty EOF chunk dropped bytes: " .. table.concat(chunks_out))
                    end

                    -- Post-emitted_open overflow aborts cleanly with ngx.ERROR instead of corrupting output.
                    local function run_overflow_case(seq)
                        local err_code = nil
                        ctx = {
                            process_sign_response = true,
                            sign_response_mode = "multi",
                            studio_project_context = { ref = "abcdefghijklmnopqrst" },
                        }
                        local fn = assert(loadfile(body_filter))
                        for _, item in ipairs(seq) do
                            _G.ngx = setmetatable({
                                status = 200,
                                var = { studio_public_origin = "https://studio.example.test:9091" },
                                ctx = ctx,
                                header = { ["Content-Type"] = "application/json" },
                                arg = { item[1], item[2] },
                            }, { __index = saved_ngx })
                            local rc = fn()
                            if rc == saved_ngx.ERROR then
                                err_code = rc
                                break
                            end
                        end
                        return err_code
                    end
                    local oversized_item = '{"path":"big","signedURL":"' .. string.rep("x", 150) .. '"}'
                    assert(run_overflow_case({
                        { '[{"path":"ok","signedURL":"/s?t=1"},', false },
                        { oversized_item .. "]", true },
                    }) == saved_ngx.ERROR, "single-chunk post-open overflow must return ngx.ERROR")
                    assert(run_overflow_case({
                        { '[{"path":"ok","signedURL":"/s?t=1"},', false },
                        { oversized_item:sub(1, 80), false },
                        { oversized_item:sub(81) .. "]", true },
                    }) == saved_ngx.ERROR, "multi-chunk post-open overflow must return ngx.ERROR")

                    -- Single sign mode rejects signedURL: null instead of emitting userdata: NULL.
                    ctx = {
                        process_sign_response = true,
                        studio_project_context = { ref = "abcdefghijklmnopqrst" },
                    }
                    local null_sign = '[{"path":"a","signedURL":null}]'
                    _G.ngx = setmetatable({
                        status = 200,
                        var = { studio_public_origin = "https://studio.example.test:9091" },
                        ctx = ctx,
                        header = { ["Content-Type"] = "application/json" },
                        arg = { null_sign, true },
                    }, { __index = saved_ngx })
                    dofile(body_filter)
                    assert(_G.ngx.arg[1] == null_sign, "single sign must pass through null signedURL: " .. tostring(_G.ngx.arg[1]))

                    _G.ngx = saved_ngx
                end)

                local failed = 0
                for _, item in ipairs(results) do
                    if not item.ok then failed = failed + 1 end
                end
                ngx.status = failed == 0 and 200 or 500
                ngx.header.content_type = "application/json"
                ngx.say(cjson.encode({ failed = failed, results = results }))
            }
        }
    }
}
]]

local file = assert(io.open("/tmp/lua-scale-test/nginx.conf", "w"))
assert(file:write(conf))
file:close()
assert(os.execute("nginx -p /tmp/lua-scale-test/ -c /tmp/lua-scale-test/nginx.conf") == true)

local http = require("resty.http")
local res, req_err = http.new():request_uri("http://127.0.0.1:19851/test/all", { method = "GET" })
assert(os.execute("nginx -p /tmp/lua-scale-test/ -c /tmp/lua-scale-test/nginx.conf -s quit") == true)
assert(res, req_err)
local payload, decode_err = cjson.decode(res.body or "")
if not payload then
    io.stderr:write("HTTP " .. tostring(res.status) .. " body=" .. tostring(res.body) .. " err=" .. tostring(decode_err) .. "\n")
    local log = io.open("/tmp/lua-scale-test/error.log", "r")
    if log then
        io.stderr:write(log:read("*a"))
        log:close()
    end
    os.exit(1)
end
for _, item in ipairs(payload.results) do
    if item.ok then
        print("PASS: " .. item.name)
    else
        print("FAIL: " .. item.name .. "\n" .. tostring(item.err))
    end
end
if payload.failed ~= 0 or res.status ~= 200 then
    local log = io.open("/tmp/lua-scale-test/error.log", "r")
    if log then
        io.stderr:write(log:read("*a"))
        log:close()
    end
    os.exit(1)
end
print("All " .. #payload.results .. " Studio Lua scale runtime tests passed")
