-- KEYS stock, epoch, reservation, status. Only the transaction owner may authorize.
local stock, epoch, ticket, status = unpack(KEYS)
local op, no, tid, uid, owner = unpack(ARGV)
if ticket ~= 'coupon:compensation:'..no or status ~= 'coupon:claim:status:'..no
    or stock ~= 'coupon:stock:'..tid or epoch ~= 'coupon:stock:epoch:'..tid then return 'MISMATCH' end
local f = redis.call('HMGET',ticket,'couponNo','templateId','userId','epoch','state','ownerId','compensationType')
if not f[1] then return 'MISSING' end
if f[1] ~= no or f[2] ~= tid or f[3] ~= uid then return 'MISMATCH' end
if not f[4] or f[4] ~= redis.call('GET',epoch) then return 'STALE' end
local state = f[5]
local valid = {RESERVED=true, PROCESSING_DB=true, COMPLETED=true, UNKNOWN=true,
    COMPENSATION_REQUIRED=true, COMPENSATING=true, COMPENSATED=true, PREPARING=true}
if not valid[state] then return 'INVALID_STATE' end
local ttl = redis.call('PTTL', ticket)
if ttl <= 0 then return 'MISSING' end
local function finish(nextState, result)
    redis.call('HSET', ticket,'state',nextState)
    redis.call('SET',status,result,'PX',ttl)
    if nextState == 'COMPLETED' or nextState == 'COMPENSATED' then
        local pending = 'coupon:pending:'..tid
        if redis.call('HGET',pending,'epoch') == f[4] and redis.call('HEXISTS',pending,'rev') == 1
            and redis.call('HEXISTS',pending,no) == 1 then
            redis.call('HINCRBY',pending,'rev',1)
            redis.call('HDEL',pending,no)
        end
    end
    return nextState
end
if op == 'CHECK' then return state end
if op == 'CONFIRM' then
    if state == 'UNKNOWN' or state == 'PROCESSING_DB' or state == 'RESERVED' or state == 'COMPLETED' then
        return finish('COMPLETED','SUCCESS')
    end
    return 'CONFLICT'
end
if op == 'BEGIN' and state == 'RESERVED' and owner ~= '' then
    redis.call('HSET',ticket,'ownerId',owner,'state','PROCESSING_DB')
    return 'ACQUIRED'
end
local holds = state == 'PROCESSING_DB' and owner ~= '' and f[6] == owner
if op == 'FAIL' and (holds or state == 'RESERVED') then return finish('UNKNOWN','PROCESSING') end
if op == 'AUTHORIZE' then
    if not holds then return 'DENIED' end
    redis.call('HSET',ticket,'compensationType','STOCK_ONLY','state','COMPENSATION_REQUIRED')
    return 'AUTHORIZED'
end
if op == 'APPLY' and state == 'COMPENSATION_REQUIRED' and f[7] == 'STOCK_ONLY' then
    local n = redis.call('GET',stock)
    if not n or (n ~= '0' and not n:match('^[1-9]%d*$')) or tonumber(n) >= 2147483647 then
        return 'INVALID_STOCK'
    end
    redis.call('HSET',ticket,'state','COMPENSATING')
    redis.call('INCR',stock)
    finish('COMPENSATED','FAILED')
    return 'APPLIED'
end
return state or 'UNKNOWN'
