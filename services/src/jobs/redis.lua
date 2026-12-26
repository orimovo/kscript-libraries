-- Every operation of the queue, each one a single run that no other client
-- comes between. The rows mean the same as in sqlite.rs, and redis.rs says
-- what each key holds. Redis keeps what a script did before it failed, so
-- whatever can say no comes before the first write.
local meta, payloads, jobs, controls, schedules, crons = KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6]
local open, spent, openIds, spentIds = KEYS[7], KEYS[8], KEYS[9], KEYS[10]
local openHeld, spentHeld, keys = KEYS[11], KEYS[12], KEYS[13]
local call = redis.call
local clock = call('TIME')
-- Microseconds stay exact in a Lua number until the year 2255.
local now = clock[1] * 1000000 + clock[2]
local millis = math.floor(now / 1000)

-- A number as text of its own would lose digits.
local function whole(number) return string.format('%.0f', number) end

-- A full server refuses the first write of a script if it could need memory,
-- and then allows all or none. After one that needs none the rest may go on:
-- without this nobody could take the jobs that fill it.
local function anyway() call('HDEL', meta, '') end

local function find(id)
  local row = call('HGET', jobs, id)
  if not row then return nil end
  local name, attempts, most, lease, key = string.match(row, '^(%S+) (%d+) (%d+) (%S+) (.*)$')
  return {name = name, attempts = tonumber(attempts), most = tonumber(most), lease = lease, key = key}
end

local function keep(id, job)
  call('HSET', jobs, id, table.concat({job.name, whole(job.attempts), whole(job.most), job.lease, job.key}, ' '))
end

local function running(held, id)
  local ends = call('ZSCORE', held, id)
  return ends and tonumber(ends) > now
end

-- Of failed jobs only those whose last attempt is over.
local function failed(id) return call('ZSCORE', spent, id) and not running(spentHeld, id) end

local function remove(ids)
  if #ids == 0 then return end
  local rows, named = call('HMGET', jobs, unpack(ids)), {}
  for _, row in ipairs(rows) do
    local key = row and string.match(row, '^%S+ %d+ %d+ %S+ (.+)$')
    if key then named[#named + 1] = key end
  end
  call('HDEL', jobs, unpack(ids))
  call('HDEL', payloads, unpack(ids))
  for _, set in ipairs({open, spent, openIds, spentIds, openHeld, spentHeld}) do call('ZREM', set, unpack(ids)) end
  if #named > 0 then call('HDEL', keys, unpack(named)) end
end

local function add(name, payload, most, due, key)
  -- After a failover that lost a moment, a counter alone could use an ID again.
  local id = whole(math.max(tonumber(call('HGET', meta, 'last') or '0') + 1, now))
  call('HSET', meta, 'last', id)
  call('HSET', payloads, id, payload)
  keep(id, {name = name, attempts = 0, most = most, lease = '-', key = key})
  call('ZADD', open, whole(due), id)
  call('ZADD', openIds, id, id)
  if key ~= '' then call('HSET', keys, key, id) end
  return id
end

local function control(name)
  local generation, stopped = string.match(call('HGET', controls, name) or '0 0', '^(%d+) (%d)$')
  return generation, stopped == '1'
end

local function refused(name, expected)
  if not expected then return false end
  local generation, stopped = control(name)
  return stopped or generation ~= expected
end

-- The job, if this lease still holds it.
local function holding(id, lease)
  local job = find(id)
  if job and job.lease == lease then
    if running(job.attempts < job.most and openHeld or spentHeld, id) then return job end
  end
end

local function page(index, held, after, limit)
  local reply, last = {'', '0', after}, after
  for _ = 1, 10 do
    local ids = call('ZRANGEBYSCORE', index, '(' .. last, '+inf', 'LIMIT', 0, 100)
    for _, id in ipairs(ids) do
      last = id
      if not running(held, id) then
        reply[#reply + 1] = id
        if #reply == limit + 3 then return reply end
      end
    end
    if #ids < 100 then return reply end
  end
  -- Many of them run right now. The caller goes on from here.
  reply[2], reply[3] = '1', last
  return reply
end

local function cron(field)
  local row = call('HGET', crons, field)
  if not row then return nil end
  local cursor, job, held, hold = string.match(row, '^(%d+) (%d+) (%d+) (%S+)$')
  return {cursor = cursor, job = job, held = held, hold = hold}
end

local function mark(field, task)
  call('HSET', crons, field, table.concat({task.cursor, task.job, task.held, task.hold}, ' '))
end

-- Why this tick cannot be used. Whoever used it first has moved the cursor.
local function undue(task, cursor, at)
  if not task then return 'skipped' end
  if tonumber(at) > now / 1000 then return 'input' end
  if task.cursor ~= cursor or tonumber(task.held) > millis then return 'skipped' end
end

local run = {}

function run.now() return {'', millis} end

function run.enqueue(name, payload, delay, most, key)
  local id = key ~= '' and call('HGET', keys, key)
  if id then
    local job = find(id)
    if job.most == tonumber(most) and call('HGET', payloads, id) == payload then return {'', id} end
    return {'conflict'}
  end
  return {'', add(name, payload, tonumber(most), now + delay * 1000000, key)}
end

function run.reserve(ttl, lease, owner, generation)
  if refused(owner, generation) then return {'stopped'} end
  local id = call('ZRANGEBYSCORE', open, '-inf', whole(now), 'LIMIT', 0, 1)[1]
  if not id then return {'empty'} end
  local job, ends = find(id), whole(now + ttl * 1000000)
  local payload = call('HGET', payloads, id)
  anyway()
  job.attempts, job.lease = job.attempts + 1, lease
  keep(id, job)
  if job.attempts < job.most then
    call('ZADD', open, ends, id)
    call('ZADD', openHeld, ends, id)
  else
    for _, set in ipairs({open, openIds, openHeld}) do call('ZREM', set, id) end
    call('ZADD', spent, ends, id)
    call('ZADD', spentIds, id, id)
    call('ZADD', spentHeld, ends, id)
  end
  return {'', id, payload, job.attempts, math.floor(ends / 1000 + 0.5)}
end

function run.ack(id, lease)
  if not holding(id, lease) then return {'', 0} end
  remove({id})
  return {'', 1}
end

function run.retry(id, lease, delay)
  local job = holding(id, lease)
  if not job then return {'', 0} end
  local left = job.attempts < job.most
  anyway()
  job.lease = '-'
  keep(id, job)
  call('ZREM', left and openHeld or spentHeld, id)
  call('ZADD', left and open or spent, whole(now + delay * 1000000), id)
  return {'', 1}
end

function run.giveUp(id, lease)
  -- Also after the lease, while nobody else has taken the job.
  local job = find(id)
  if not job or job.lease ~= lease then return {'', 0} end
  anyway()
  job.lease, job.attempts = '-', job.most
  keep(id, job)
  for _, set in ipairs({open, openIds, openHeld, spentHeld}) do call('ZREM', set, id) end
  call('ZADD', spent, whole(now), id)
  call('ZADD', spentIds, id, id)
  return {'', 1}
end

function run.failed()
  return {'', call('ZCARD', spent) - call('ZCOUNT', spentHeld, '(' .. whole(now), '+inf')}
end

function run.failedIds(after, limit) return page(spentIds, spentHeld, after, tonumber(limit)) end

function run.inspectFailed(id)
  if not failed(id) then return {'missing'} end
  return {'', call('HGET', payloads, id), find(id).attempts}
end

function run.pruneFailed(age, limit)
  local ids = call('ZRANGEBYSCORE', spent, '-inf', whole(now - age * 1000000), 'LIMIT', 0, limit)
  remove(ids)
  return {'', #ids}
end

function run.retryFailed(id)
  if not failed(id) then return {'', 0} end
  local job = find(id)
  job.attempts, job.lease = 0, '-'
  keep(id, job)
  for _, set in ipairs({spent, spentIds, spentHeld}) do call('ZREM', set, id) end
  call('ZADD', open, whole(now), id)
  call('ZADD', openIds, id, id)
  return {'', 1}
end

function run.forgetFailed(id)
  if not failed(id) then return {'', 0} end
  remove({id})
  return {'', 1}
end

function run.waiting()
  local later = '(' .. whole(now)
  local held = call('ZCOUNT', openHeld, later, '+inf')
  return {'', call('ZCOUNT', open, '-inf', whole(now)), call('ZCOUNT', open, later, '+inf') - held,
    held + call('ZCOUNT', spentHeld, later, '+inf')}
end

function run.waitingIds(after, limit) return page(openIds, openHeld, after, tonumber(limit)) end

function run.inspectWaiting(id)
  local due = call('ZSCORE', open, id)
  if not due or running(openHeld, id) then return {'missing'} end
  local job = find(id)
  return {'', call('HGET', payloads, id), job.attempts, job.most, math.floor((due - now) / 1000 + 0.5)}
end

function run.failWaiting(id)
  if not call('ZSCORE', open, id) or running(openHeld, id) then return {'', 0} end
  local job = find(id)
  job.attempts, job.lease = job.most, '-'
  keep(id, job)
  for _, set in ipairs({open, openIds, openHeld}) do call('ZREM', set, id) end
  call('ZADD', spent, whole(now), id)
  call('ZADD', spentIds, id, id)
  return {'', 1}
end

-- `passed` were running when an earlier step came by.
function run.clear(limit, passed)
  local ids, free = call('ZRANGEBYSCORE', open, '-inf', '+inf', 'LIMIT', passed, limit), {}
  for _, id in ipairs(ids) do
    if not running(openHeld, id) then free[#free + 1] = id end
  end
  remove(free)
  return {'', #free, #ids - #free, #ids == tonumber(limit) and 1 or 0}
end

function run.schedule(name, task, payload, most, interval, generation)
  if refused(name, generation) then return {'stopped'} end
  local field = name .. ' ' .. task
  local job, due = string.match(call('HGET', schedules, field) or '', '^(%d+) (%d+)$')
  if job and (tonumber(due) > now or call('HEXISTS', jobs, job) == 1) then return {'skipped'} end
  local id = add(name, payload, tonumber(most), now, '')
  call('HSET', schedules, field, id .. ' ' .. whole(now + interval * 1000000))
  return {'', id}
end

function run.intervalEnd(field)
  local due = string.match(call('HGET', schedules, field) or '', '^%d+ (%d+)$')
  if not due then return {'missing'} end
  return {'', whole(due / 1000)}
end

function run.generation(name) return {'', (control(name))} end

function run.switch(name, stop)
  local generation, stopped = control(name)
  if stopped == (stop == '1') then return {'', 0} end
  anyway()
  call('HSET', controls, name, whole(generation + 1) .. ' ' .. stop)
  return {'', 1}
end

function run.cronState(field)
  local task = cron(field)
  if not task then
    task = {cursor = whole(millis), job = '0', held = '0', hold = '-'}
    mark(field, task)
  end
  return {'', millis, task.cursor, whole(math.max(task.held - millis, 0))}
end

function run.cronFire(name, field, cursor, at, payload, most, overlap, generation)
  if refused(name, generation) then return {'stopped'} end
  local task = cron(field)
  local why = undue(task, cursor, at)
  if why then return {why} end
  local last, id = find(task.job), false
  -- A job that failed for good does not stand in the way of the next.
  if overlap == '1' or not last or (last.attempts >= last.most and not running(spentHeld, task.job)) then
    id = add(name, payload, tonumber(most), now, '')
    task.job = id
  end
  task.cursor = at
  mark(field, task)
  return {'', id}
end

function run.cronHold(name, field, cursor, at, seconds, hold, generation)
  if refused(name, generation) then return {'stopped'} end
  local task = cron(field)
  local why = undue(task, cursor, at)
  if why then return {why} end
  task.hold, task.held = hold, whole(millis + seconds * 1000)
  mark(field, task)
  return {''}
end

function run.cronDone(field, hold, at)
  local task = cron(field)
  if not task or task.hold ~= hold or tonumber(task.cursor) >= tonumber(at) or tonumber(at) > millis then return {'', 0} end
  anyway()
  task.cursor, task.hold, task.held = at, '-', '0'
  mark(field, task)
  return {'', 1}
end

return run[ARGV[1]](unpack(ARGV, 2))
