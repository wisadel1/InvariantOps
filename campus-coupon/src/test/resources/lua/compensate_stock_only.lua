-- 单机 Redis 练习。只回补库存，保留已领券用户标记。
-- KEYS: coupon:stock:<templateId>, coupon:compensation:<couponNo>
-- ARGV: userId, templateId, [CHECK 仅查询]
local stockKey, recordKey = KEYS[1], KEYS[2]
local userId, templateId, mode = ARGV[1], ARGV[2], ARGV[3]
if #KEYS ~= 2 or #ARGV < 2 or #ARGV > 3 or (mode and mode ~= 'CHECK')
    or not userId:match('^%d+$') or not templateId:match('^%d+$')
    or stockKey ~= 'coupon:stock:' .. templateId then
    return 'MISMATCH'
end

if redis.call('TYPE', recordKey).ok ~= 'hash' then
    return 'MISSING_RECORD'
end
local fields = redis.call('HMGET', recordKey,
    'couponNo', 'userId', 'templateId', 'compensationType', 'state')
if not fields[1] or fields[1] == '' or recordKey ~= 'coupon:compensation:' .. fields[1]
    or fields[2] ~= userId or fields[3] ~= templateId or fields[4] ~= 'STOCK_ONLY' then
    return 'MISMATCH'
end

local state = fields[5]
if state == 'COMPENSATED' or state == 'COMPLETED' or state == 'RESERVED'
    or state == 'COMPENSATING' then
    return state
end
if state ~= 'COMPENSATION_REQUIRED' then
    return 'UNKNOWN'
end
if mode == 'CHECK' then
    return state
end

-- Redis 脚本出错不会撤销已执行命令。先检查类型、规范整数格式和数据库 INT 上界。
if redis.call('TYPE', stockKey).ok ~= 'string' then
    return 'INVALID_STOCK'
end
local stock = redis.call('GET', stockKey)
if (stock ~= '0' and not stock:match('^[1-9]%d*$')) or tonumber(stock) >= 2147483647 then
    return 'INVALID_STOCK'
end

-- 若后续发生运行时错误，保留中间状态供核查，禁止自动再次回补。
redis.call('HSET', recordKey, 'state', 'COMPENSATING')
redis.call('INCR', stockKey)
redis.call('HSET', recordKey, 'state', 'COMPENSATED')
return 'APPLIED'
