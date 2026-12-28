-- Ordinary stock lifecycle. No unconditional reset.
local stock, epoch = unpack(KEYS)
local op, value, token = unpack(ARGV)
local tid = stock:match('^coupon:stock:(%d+)$')
if not tid or epoch ~= 'coupon:stock:epoch:'..tid then return 0 end
local pending = 'coupon:pending:'..tid
local n = tonumber(value)
if not token or token == '' or not n or n ~= math.floor(n) then return 0 end
if op == 'ADJUST' then
    if redis.call('GET', epoch) ~= token then return 0 end
    local current = redis.call('GET',stock)
    if not current or not current:match('^%d+$') then return 0 end
    n = n + tonumber(current)
elseif op == 'INIT' then
    if redis.call('EXISTS',stock,epoch,pending) ~= 0 then return 0 end
else return 0 end
if n < 0 or n > 2147483647 then return 0 end
if op == 'INIT' then
    redis.call('HSET', pending, 'epoch', token, 'rev', 0)
    redis.call('SET', epoch, token)
elseif redis.call('HGET',pending,'epoch') == token and redis.call('HEXISTS',pending,'rev') == 1 then
    redis.call('HINCRBY',pending,'rev',1)
end
redis.call('SET', stock, string.format('%.0f',n))
return 1
