-- Human only, after DB and queue checks under a write freeze.
local stock, epoch, pending = unpack(KEYS)
local binding, before, target, fresh, deadline = unpack(ARGV)
local tid, token, rev = binding:match('^STOCK_GUARD:(%d+):([%w_-]+):(%d+)$')
if not tid or stock ~= 'coupon:stock:'..tid or epoch ~= 'coupon:stock:epoch:'..tid
    or pending ~= 'coupon:pending:'..tid or not deadline or not deadline:match('^%d+$')
    or tonumber(redis.call('TIME')[1]) >= tonumber(deadline)
    or not fresh:match('^[%w_-]+$') or fresh == token
    or not before:match('^%d+$') or not target:match('^%d+$')
    or tonumber(target) <= tonumber(before) or tonumber(target) > 2147483647
    or redis.call('GET',stock) ~= before or redis.call('GET',epoch) ~= token
    or redis.call('TTL',pending) ~= -1 or redis.call('HLEN',pending) ~= 2
    or redis.call('HGET',pending,'epoch') ~= token or redis.call('HGET',pending,'rev') ~= rev
    then return 0 end
redis.call('HSET',pending,'epoch',fresh,'rev',0)
redis.call('SET',epoch,fresh)
redis.call('SET',stock,target)
return 1
