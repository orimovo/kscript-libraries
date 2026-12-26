-- Every operation of the shared state, each one a single run that no other
-- client comes between. redis.rs says what each key holds. An end is a time
-- of this server in microseconds, which a Lua number holds exactly.
local meta, values, ends = KEYS[1], KEYS[2], KEYS[3]
local locks, lockEnds = KEYS[4], KEYS[5]
local limits, limitEnds, limitNames = KEYS[6], KEYS[7], KEYS[8]
-- Only of the values that a group lists: the member of each, and the members
-- in order.
local names, named = KEYS[9], KEYS[10]
local call = redis.call
local clock = call('TIME')
local now = clock[1] * 1000000 + clock[2]
-- What ended goes a little at a time, or at once when there is no room.
local TIDY, STEP = 20, 1000

local function whole(number) return string.format('%.0f', number) end
local function later(millis) return whole(now + millis * 1000) end

local function live(set, key)
  local at = call('ZSCORE', set, key)
  return at and tonumber(at) > now and tonumber(at)
end

-- What the group and the key of a listed value count, beside its own bytes.
local function labels(key)
  local size = call('HSTRLEN', names, key)
  return size > 0 and size - #key - 2 or 0
end

local function unname(key)
  local member = call('HGET', names, key)
  if not member then return end
  call('ZREM', named, member)
  call('HDEL', names, key)
end

local function drop(keys)
  if #keys == 0 then return end
  local bytes = 0
  for _, key in ipairs(keys) do
    bytes = bytes + call('HSTRLEN', values, key) + labels(key)
    unname(key)
  end
  call('HDEL', values, unpack(keys))
  call('ZREM', ends, unpack(keys))
  call('HINCRBY', meta, 'bytes', -bytes)
end

local function ended(set, count) return call('ZRANGEBYSCORE', set, '-inf', whole(now), 'LIMIT', 0, count) end

local function unlockEnded(count)
  local keys = ended(lockEnds, count)
  if #keys == 0 then return end
  call('HDEL', locks, unpack(keys))
  call('ZREM', lockEnds, unpack(keys))
end

local function dropWindows(names)
  if #names == 0 then return 0 end
  call('HDEL', limits, unpack(names))
  call('ZREM', limitEnds, unpack(names))
  call('ZREM', limitNames, unpack(names))
  return #names
end

-- Those that end first go until this value fits. False if one step is not
-- enough: what it freed stays free, and the caller comes again.
local function store(key, value, ttl, rows, bytes, group, name)
  drop(ended(ends, TIDY))
  local there = call('ZSCORE', ends, key)
  local listed = (group or '') ~= ''
  local size = #value + (listed and #group + #name or 0) - (there and call('HSTRLEN', values, key) + labels(key) or 0)
  local overRows = call('ZCARD', ends) + (there and 0 or 1) - rows
  local overBytes = tonumber(call('HGET', meta, 'bytes') or '0') + size - bytes
  if overRows > 0 or overBytes > 0 then
    local gone = {}
    for _, other in ipairs(call('ZRANGE', ends, 0, STEP - 1)) do
      if overRows <= 0 and overBytes <= 0 then break end
      if other ~= key then
        gone[#gone + 1] = other
        overRows, overBytes = overRows - 1, overBytes - call('HSTRLEN', values, other) - labels(other)
      end
    end
    drop(gone)
    if overRows > 0 or overBytes > 0 then return false end
  end
  -- A value written without a group is listed no more.
  unname(key)
  if listed then
    local member = group .. '\0' .. name .. '\0' .. key
    call('HSET', names, key, member)
    call('ZADD', named, 0, member)
  end
  call('HSET', values, key, value)
  call('ZADD', ends, later(ttl), key)
  call('HINCRBY', meta, 'bytes', size)
  return true
end

local function holds(lock, lease) return live(lockEnds, lock) and call('HGET', locks, lock) == lease end

local run = {}

function run.get(key) return {'', live(ends, key) and call('HGET', values, key)} end

function run.left(key)
  local at = live(ends, key)
  return {'', at and tostring(math.max(math.ceil((at - now) / 1000), 1))}
end

function run.put(key, value, ttl, rows, bytes, keep, group, name)
  if keep == '1' and live(ends, key) then return {'', call('HGET', values, key)} end
  if not store(key, value, ttl, tonumber(rows), tonumber(bytes), group, name) then return {'full'} end
  return {'', false}
end

function run.save(key, value, ttl, rows, bytes, lock, lease)
  if not holds(lock, lease) then return {'', 0} end
  if not store(key, value, ttl, tonumber(rows), tonumber(bytes)) then return {'full'} end
  return {'', 1}
end

-- A NUL ends the group and the name in a member, and none holds one.
function run.names(group, after, limit)
  drop(ended(ends, STEP))
  local found = {''}
  local from = after == '' and '[' .. group .. '\0' or '(' .. group .. '\0' .. after .. '\0\255'
  while #found <= tonumber(limit) do
    local some = call('ZRANGEBYLEX', named, from, '(' .. group .. '\1', 'LIMIT', 0, STEP)
    if #some == 0 then break end
    for _, member in ipairs(some) do
      local name, key = string.match(member, '^[^%z]*%z([^%z]*)%z(.*)$')
      if #found <= tonumber(limit) and live(ends, key) then found[#found + 1] = name end
      from = '(' .. member
    end
  end
  return found
end

function run.forget(key)
  local there = live(ends, key)
  if call('ZSCORE', ends, key) then drop({key}) end
  return {'', there and 1 or 0}
end

function run.acquire(key, lease, ttl, most)
  if live(lockEnds, key) then return {'', false} end
  unlockEnded(TIDY)
  local function full() return not call('ZSCORE', lockEnds, key) and call('ZCARD', lockEnds) >= tonumber(most) end
  if full() then unlockEnded(STEP) end
  -- Live ones are never removed, so a full table says no.
  if full() then return {'', false} end
  local at = later(ttl)
  call('HSET', locks, key, lease)
  call('ZADD', lockEnds, at, key)
  return {'', math.floor(at / 1000)}
end

function run.unlock(key, lease)
  if not holds(key, lease) then return {'', 0} end
  call('HDEL', locks, key)
  call('ZREM', lockEnds, key)
  return {'', 1}
end

function run.free(key)
  local there = live(lockEnds, key)
  call('HDEL', locks, key)
  call('ZREM', lockEnds, key)
  return {'', there and 1 or 0}
end

function run.extend(key, lease, ttl)
  if not holds(key, lease) then return {'', 0} end
  -- A full server refuses a first write that could need memory. This one needs none.
  call('ZREM', lockEnds, key)
  call('ZADD', lockEnds, later(ttl), key)
  return {'', 1}
end

-- What a window has counted, and how long it lasts, from 1 ms up.
local function window(name, per)
  local at = live(limitEnds, name)
  if not at then return 0, tonumber(per), false end
  return tonumber(call('HGET', limits, name)), math.max(math.ceil((at - now) / 1000), 1), true
end

function run.take(key, per, limit, cost, most)
  local name = key .. ':' .. per
  local used, left, open = window(name, per)
  limit, cost = tonumber(limit), tonumber(cost)
  if cost > limit - used then return {'', 0, math.max(limit - used, 0), left} end
  if not open then
    dropWindows(ended(limitEnds, TIDY))
    local function full() return not call('ZSCORE', limitEnds, name) and call('ZCARD', limitEnds) >= tonumber(most) end
    if full() then dropWindows(ended(limitEnds, STEP)) end
    if full() then return {'', 0, 0, left} end
    call('ZADD', limitEnds, later(per), name)
    call('ZADD', limitNames, 0, name)
  end
  call('HSET', limits, name, whole(used + cost))
  return {'', 1, limit - used - cost, left}
end

function run.peek(key, per, limit)
  local used, left = window(key .. ':' .. per, per)
  local rest = math.max(tonumber(limit) - used, 0)
  return {'', rest > 0 and 1 or 0, rest, left}
end

function run.reset(key)
  return {'', dropWindows(call('ZRANGEBYLEX', limitNames, '[' .. key .. ':', '(' .. key .. ';', 'LIMIT', 0, STEP))}
end

return run[ARGV[1]](unpack(ARGV, 2))
