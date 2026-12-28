-- KEYS stock, claimed users, epoch, reservation, public status
local stock, users, epochKey, ticket, status = unpack(KEYS)
local uid, ttl = unpack(ARGV)
local tid = stock:match('^coupon:stock:(%d+)$')
local no = ticket:match('^coupon:compensation:(C%x+)$')
if not tid or not no or status ~= 'coupon:claim:status:'..no or
    users ~= 'coupon:claimed:users:'..tid or epochKey ~= 'coupon:stock:epoch:'..tid or
    not uid:match('^%d+$') or not ttl:match('^%d+$') or tonumber(ttl) < 1 then return -2 end
local epoch = redis.call('GET',epochKey)
local n = redis.call('GET',stock)
if not epoch or epoch == '' or not n or (n ~= '0' and not n:match('^[1-9]%d*$'))
    or tonumber(n) > 2147483647 or redis.call('EXISTS',ticket,status) > 0 then return -2 end
if n == '0' then return 0 end
if redis.call('SISMEMBER',users,uid) == 1 then return -1 end
-- A missing legacy index stays unknown until offline reconciliation.
local pending = 'coupon:pending:'..tid
if redis.call('HGET',pending,'epoch') == epoch and redis.call('HEXISTS',pending,'rev') == 1 then
    redis.call('HINCRBY',pending,'rev',1)
    redis.call('HSET',pending,no,1)
end
redis.call('HSET',ticket,'couponNo',no,'templateId',tid,'userId',uid,'epoch',epoch,'state','PREPARING')
redis.call('EXPIRE',ticket,86400)
redis.call('SADD',users,uid)
if redis.call('TTL',users) < 0 then redis.call('EXPIRE',users,ttl) end
redis.call('DECR',stock)
redis.call('SET',status,'PROCESSING','EX',86400)
redis.call('HSET',ticket,'state','RESERVED')
return 1
