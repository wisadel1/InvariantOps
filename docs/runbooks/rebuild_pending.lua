-- Offline owner maintenance only. Never changes stock. Archive old evidence first.
local stock, epoch, pending = unpack(KEYS)
local tid = stock:match('^coupon:stock:(%d+)$')
local old, observed, fresh = unpack(ARGV)
if not tid or epoch ~= 'coupon:stock:epoch:'..tid or pending ~= 'coupon:pending:'..tid
    or not old or old == '' or not fresh or not fresh:match('^[%w_-]+$') or old == fresh
    or not observed:match('^%d+$') or redis.call('GET',stock) ~= observed
    or redis.call('GET',epoch) ~= old then return 0 end
redis.call('SET',epoch,fresh)
redis.call('DEL',pending)
redis.call('HSET',pending,'epoch',fresh,'rev',0)
return 1
