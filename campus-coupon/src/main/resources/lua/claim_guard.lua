-- Snapshot one single-node Redis template atomically. Invalid metadata is unknown.
local stock, epoch, pending = unpack(KEYS)
local token = redis.call('GET',epoch)
local rev = redis.call('HGET',pending,'rev')
local value = redis.call('GET',stock)
if not token or not token:match('^[%w_-]+$') or redis.call('HGET',pending,'epoch') ~= token
    or not rev or not rev:match('^%d+$') or redis.call('TTL',pending) ~= -1
    or not value or not value:match('^%d+$') then return nil end
return token..':'..rev..':'..value..':'..(redis.call('HLEN',pending)-2)
