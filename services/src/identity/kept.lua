-- Sessions in Redis, each one a hash that ends by itself. kept.rs says what
-- each key holds. A time is one of this server in milliseconds, but the end of
-- a guest, which the provider signed. Every operation is a single run.
--
-- ARGV[1] names the operation and KEYS[1] is `meta`. Its name without those
-- four letters starts every key.
local base = string.sub(KEYS[1], 1, -5)
local call = redis.call
local clock = call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)
local op, key = ARGV[1], KEYS[2]

local function whole(number) return string.format('%.0f', number) end

local function field(name) return call('HGET', key, name) end

-- The keys that one account has, by their end, so that they can go with it.
local function list(subject, name, ends)
  local set = base .. 'u:' .. subject
  call('ZREMRANGEBYSCORE', set, '-inf', whole(now))
  call('ZADD', set, whole(ends), name)
  local last = call('ZRANGE', set, -1, -1, 'WITHSCORES')
  call('PEXPIREAT', set, last[2])
end

local function unlist(subject, name)
  if subject then call('ZREM', base .. 'u:' .. subject, name) end
end

local function name(full) return string.sub(full, #base + 1) end

-- When a session ends: at its fixed end, or after its quiet time.
local function ends(expires, idle)
  if idle == 0 then return expires end
  return math.min(expires, now + idle * 1000)
end

local function signed()
  return call('HEXISTS', key, 'user') == 1
end

local function values()
  local all, found = call('HGETALL', key), {}
  for i = 1, #all, 2 do
    local at = string.match(all[i], '^v:(.*)$')
    if at then found[#found + 1] = { at, all[i + 1] } end
  end
  table.sort(found, function(a, b) return a[1] < b[1] end)
  return found
end

local function remove(at) return call('HDEL', key, 'v:' .. at, 'f:' .. at) end

if op == 'bearer' then
  -- user, subject, mark, seconds
  local at = now + tonumber(ARGV[5]) * 1000
  call('HSET', key, 'user', ARGV[2], 'subject', ARGV[3], 'mark', ARGV[4], 'expires', whole(at))
  call('PEXPIREAT', key, whole(at))
  list(ARGV[3], name(key), at)
  return { '', whole(at) }
end

-- Reads a session and, for a browser, notes the visit.
if op == 'visit' then
  -- seconds between two notes of a visit
  local found = call('HMGET', key, 'user', 'subject', 'mark', 'expires', 'idle',
    'seen', 'auth', 'passkey', 'method')
  if not found[4] then return { '' } end
  local expires, idle = tonumber(found[4]), tonumber(found[5] or '0')
  if found[1] and idle > 0 and tonumber(found[6]) < now - tonumber(ARGV[2]) * 1000 then
    call('HSET', key, 'seen', whole(now))
    local at = ends(expires, idle)
    call('PEXPIREAT', key, whole(at))
    list(found[2], name(key), expires)
  end
  return { '', found[1] or '', found[2] or '', found[3] or '', found[4],
    found[7] or '', found[8] or '', found[9] or '', whole(now) }
end

if op == 'open' then
  -- KEYS: meta, the new session, the guest it takes over, the guests
  -- user, subject, mark, seconds, idle seconds or 0, method, passkey or 0
  local guest, guests = KEYS[3], KEYS[4]
  if call('EXISTS', guest) == 1 and call('HEXISTS', guest, 'user') == 0 then
    call('RENAME', guest, key)
    call('ZREM', guests, name(guest))
  end
  local expires, idle = now + tonumber(ARGV[5]) * 1000, tonumber(ARGV[6])
  call('HDEL', key, 'seen', 'passkey')
  call('HSET', key, 'user', ARGV[2], 'subject', ARGV[3], 'mark', ARGV[4],
    'expires', whole(expires), 'idle', whole(idle), 'auth', whole(now), 'method', ARGV[7])
  if idle > 0 then call('HSET', key, 'seen', whole(now)) end
  if ARGV[8] == '1' then call('HSET', key, 'passkey', whole(now)) end
  call('PEXPIREAT', key, whole(ends(expires, idle)))
  list(ARGV[3], name(key), expires)
  return { '' }
end

if op == 'rotate' then
  -- KEYS: meta, the old session, the new one
  -- passkey or 0
  if not signed() then return { '', '0' } end
  local subject, expires = field('subject'), tonumber(field('expires'))
  call('RENAME', key, KEYS[3])
  if ARGV[2] == '1' then call('HSET', KEYS[3], 'passkey', whole(now)) end
  unlist(subject, name(key))
  list(subject, name(KEYS[3]), expires)
  return { '', whole(math.max(1, math.floor((expires - now) / 1000))) }
end

if op == 'move' then
  -- KEYS: meta, the guest, its new key, the guests
  -- seconds
  if call('EXISTS', key) == 0 or signed() then return { '' } end
  local at = now + tonumber(ARGV[2]) * 1000
  call('RENAME', key, KEYS[3])
  call('HSET', KEYS[3], 'expires', whole(at))
  call('PEXPIREAT', KEYS[3], whole(at))
  call('ZREM', KEYS[4], name(key))
  call('ZADD', KEYS[4], whole(at), name(KEYS[3]))
  return { '' }
end

if op == 'drop' then
  -- KEYS: meta, the session, the guests
  local subject = field('subject')
  local gone = call('DEL', key)
  unlist(subject, name(key))
  call('ZREM', KEYS[3], name(key))
  return { '', whole(gone) }
end

if op == 'forgetUser' then
  -- KEYS: meta, the list of one account
  for _, one in ipairs(call('ZRANGE', key, 0, -1)) do call('DEL', base .. one) end
  call('DEL', key)
  return { '' }
end

if op == 'hold' then
  -- KEYS: meta, the guest, the guests
  -- end in milliseconds, most holders
  if call('EXISTS', key) == 1 then return { '' } end
  call('ZREMRANGEBYSCORE', KEYS[3], '-inf', whole(now))
  if call('ZCARD', KEYS[3]) >= tonumber(ARGV[3]) then return { 'full' } end
  call('HSET', key, 'expires', ARGV[2])
  call('PEXPIREAT', key, ARGV[2])
  call('ZADD', KEYS[3], ARGV[2], name(key))
  return { '' }
end

if op == 'put' then
  -- key, value, flash, most values, most bytes
  if call('EXISTS', key) == 0 then return { 'credentials' } end
  local count, bytes = 1, #ARGV[2] + #ARGV[3]
  for _, one in ipairs(values()) do
    if one[1] ~= ARGV[2] then
      count, bytes = count + 1, bytes + #one[1] + #one[2]
    end
  end
  if count > tonumber(ARGV[5]) or bytes > tonumber(ARGV[6]) then return { 'input' } end
  call('HSET', key, 'v:' .. ARGV[2], ARGV[3])
  if ARGV[4] == '1' then
    call('HSET', key, 'f:' .. ARGV[2], '1')
  else
    call('HDEL', key, 'f:' .. ARGV[2])
  end
  return { '' }
end

-- `get` takes a flashed value and `pull` any.
if op == 'get' or op == 'pull' then
  local value = field('v:' .. ARGV[2])
  if not value then return { 'missing' } end
  if op == 'pull' or call('HEXISTS', key, 'f:' .. ARGV[2]) == 1 then remove(ARGV[2]) end
  return { '', value }
end

if op == 'has' then
  return { '', whole(call('HEXISTS', key, 'v:' .. ARGV[2])) }
end

if op == 'forget' then
  local found = call('HEXISTS', key, 'v:' .. ARGV[2])
  remove(ARGV[2])
  return { '', whole(found) }
end

if op == 'flush' then
  local found = values()
  for _, one in ipairs(found) do remove(one[1]) end
  return { '', whole(#found) }
end

-- `all` takes the flashed values it gives, `look` gives none of them.
if op == 'all' or op == 'look' then
  local reply = { '' }
  for _, one in ipairs(values()) do
    local flash = call('HEXISTS', key, 'f:' .. one[1]) == 1
    if op == 'all' or not flash then
      reply[#reply + 1] = one[1]
      reply[#reply + 1] = one[2]
      if flash then remove(one[1]) end
    end
  end
  return reply
end

return { 'storage' }
