package com.campus.coupon.template.service.impl;

import com.alibaba.fastjson2.JSON;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.campus.coupon.common.BusinessException;
import com.campus.coupon.common.ErrorCode;
import com.campus.coupon.common.PageResponse;
import com.campus.coupon.coupon.constant.CouponRedisKeys;
import com.campus.coupon.template.constant.TemplateRedisKeys;
import com.campus.coupon.template.dto.StockResponse;
import com.campus.coupon.template.dto.TemplateClaimMeta;
import com.campus.coupon.template.dto.TemplateCreateRequest;
import com.campus.coupon.template.dto.TemplateResponse;
import com.campus.coupon.template.entity.CouponTemplate;
import com.campus.coupon.template.mapper.CouponTemplateMapper;
import com.campus.coupon.template.service.CouponTemplateService;
import jakarta.annotation.Resource;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataAccessException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.time.Duration;
import java.time.LocalDateTime;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Function;
import java.util.stream.Collectors;

@Slf4j
@Service
public class CouponTemplateServiceImpl implements CouponTemplateService {
    private static final String NULL_CACHE_VALUE = "__NULL__";
    private static final Duration DETAIL_CACHE_TTL = Duration.ofMinutes(10);
    private static final Duration NULL_CACHE_TTL = Duration.ofMinutes(2);
    private static final long SINGLEFLIGHT_WAIT_SECONDS = 5L;

    @Resource
    private CouponTemplateMapper couponTemplateMapper;

    @Resource
    private StringRedisTemplate stringRedisTemplate;

    @Value("${app.cache.template-detail-enabled:true}")
    private boolean templateDetailCacheEnabled;

    private final ConcurrentHashMap<String, CompletableFuture<TemplateResponse>> inFlightDetailLoads =
            new ConcurrentHashMap<>();

    private final ConcurrentHashMap<String, CompletableFuture<TemplateClaimMeta>> inFlightClaimMetaLoads =
            new ConcurrentHashMap<>();

    @Override
    @Transactional(rollbackFor = Exception.class)
    public String createTemplate(TemplateCreateRequest request){
        if(!request.getValidStart().isBefore(request.getValidEnd())){
            throw new BusinessException(ErrorCode.INVALID_PARAMETER);
        }

        CouponTemplate template = new CouponTemplate();
        template.setTemplateNo(generateTemplateNo());
        template.setName(request.getName());
        template.setTotalQuantity(request.getTotalQuantity());
        template.setIssuedQuantity(0);
        template.setValidStart(request.getValidStart());
        template.setValidEnd(request.getValidEnd());
        template.setStatus(1);
        template.setCreatedAt(LocalDateTime.now());

        couponTemplateMapper.insert(template);
        //在数据库操作完成且成功后进行redis插入，避免数据库提交失败回滚而redis提交成功造成的数据差异
        TransactionSynchronizationManager.registerSynchronization(
                new TransactionSynchronization() {
                    @Override
                    public void afterCommit(){
                        changeStock(template.getId(), "INIT", template.getTotalQuantity(),
                                java.util.UUID.randomUUID().toString());
                    }
                }
        );
        return template.getTemplateNo();
    }

    @Override
    public TemplateResponse getByTemplateNo(String templateNo) {
        if (!templateDetailCacheEnabled) {
            return toResponse(getTemplateByNo(templateNo));
        }

        return loadWithSingleflightAndCache(
                TemplateRedisKeys.detailKey(templateNo),
                templateNo,
                TemplateResponse.class,
                inFlightDetailLoads,
                this::toResponse
        );
    }

    @Override
    public TemplateClaimMeta getClaimMetaByTemplateNo(String templateNo) {
        if (!templateDetailCacheEnabled) {
            return toClaimMeta(getTemplateByNo(templateNo));
        }

        return loadWithSingleflightAndCache(
                TemplateRedisKeys.claimMetaKey(templateNo),
                templateNo,
                TemplateClaimMeta.class,
                inFlightClaimMetaLoads,
                this::toClaimMeta
        );
    }

    @Override
    public PageResponse<TemplateResponse> pageList(Long current, Long size){
        Page<CouponTemplate> page = new Page<>(current, size);
        Page<CouponTemplate> result = couponTemplateMapper.selectPage(page, null);

        List<TemplateResponse> records = result.getRecords().stream().map(this::toResponse).collect(Collectors.toList());

        return PageResponse.of(result.getTotal(), result.getCurrent(), result.getSize(), records);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void updateTemplate(String templateNo, TemplateCreateRequest request){
        if(!request.getValidStart().isBefore(request.getValidEnd())){
            throw new BusinessException(ErrorCode.INVALID_PARAMETER);
        }

        CouponTemplate existing = getTemplateByNo(templateNo);
        if(request.getTotalQuantity() < existing.getIssuedQuantity()){
            throw new BusinessException(ErrorCode.INVALID_PARAMETER);
        }

        int stockDelta = request.getTotalQuantity() - existing.getTotalQuantity();

        String epoch = stringRedisTemplate.opsForValue().get(CouponRedisKeys.epoch(existing.getId()));
        if (stockDelta != 0 && (epoch == null || stringRedisTemplate.opsForValue()
                .get(CouponRedisKeys.stockKey(existing.getId())) == null)) {
            throw new BusinessException(ErrorCode.REDIS_UNAVAILABLE);
        }
        existing.setName(request.getName());
        existing.setTotalQuantity(request.getTotalQuantity());
        existing.setValidStart(request.getValidStart());
        existing.setValidEnd(request.getValidEnd());
        couponTemplateMapper.updateById(existing);

        TransactionSynchronizationManager.registerSynchronization(
                new TransactionSynchronization() {
                    @Override
                    public void afterCommit() {
                        if (stockDelta != 0) {
                            try {
                                changeStock(existing.getId(), "ADJUST", stockDelta, epoch);
                            } catch (DataAccessException e) {
                                log.error("更新模板库存同步Redis失败，需对账核查：templateId={}, delta={}",
                                        existing.getId(), stockDelta, e);
                            }
                        }
                        evictCacheSafely(TemplateRedisKeys.detailKey(templateNo), templateNo);
                        evictCacheSafely(TemplateRedisKeys.claimMetaKey(templateNo), templateNo);
                    }
                }
        );
    }

    @Override
    public StockResponse getStock(String templateNo){
        CouponTemplate template = getTemplateByNo(templateNo);
        StockResponse response = new StockResponse();
        String redisStock = stringRedisTemplate.opsForValue().get(
                CouponRedisKeys.stockKey(template.getId())
        );
        if(redisStock == null){
            throw new BusinessException(ErrorCode.STOCK_CACHE_MISSING);
        }

        int redisRemaining;
        try{
            redisRemaining = Integer.parseInt(redisStock);
        }catch (NumberFormatException e){
            throw new BusinessException(ErrorCode.STOCK_CACHE_INVALID);
        }
        int dbRemaining = template.getTotalQuantity() - template.getIssuedQuantity();
        response.setTemplateNo(templateNo);
        response.setTotalQuantity(template.getTotalQuantity());
        response.setIssuedQuantity(template.getIssuedQuantity());
        response.setDbRemaining(dbRemaining);
        response.setRedisRemaining(redisRemaining);
        return response;
    }

    private <T> T loadWithSingleflightAndCache(
            String cacheKey,
            String templateNo,
            Class<T> type,
            ConcurrentHashMap<String, CompletableFuture<T>> inFlightMap,
            Function<CouponTemplate, T> mapper
    ) {
        T cached = readCacheOrThrow(cacheKey, type);
        if (cached != null) {
            return cached;
        }

        CompletableFuture<T> newFuture = new CompletableFuture<>();
        CompletableFuture<T> existingFuture = inFlightMap.putIfAbsent(templateNo, newFuture);
        if (existingFuture != null) {
            return awaitInFlight(existingFuture);
        }

        try {
            T doubleChecked = readCacheOrThrow(cacheKey, type);
            if (doubleChecked != null) {
                newFuture.complete(doubleChecked);
                return doubleChecked;
            }

            T loaded = loadFromDbAndWriteCache(templateNo, cacheKey, mapper);
            newFuture.complete(loaded);
            return loaded;
        } catch (Throwable t) {
            newFuture.completeExceptionally(t);
            throw t;
        } finally {
            inFlightMap.remove(templateNo, newFuture);
        }
    }

    private <T> T readCacheOrThrow(String key, Class<T> type) {
        String cached;
        try {
            cached = stringRedisTemplate.opsForValue().get(key);
        } catch (DataAccessException e) {
            log.warn("读取模板缓存失败，降级直查数据库：key={}", key, e);
            return null;
        }
        if (cached == null) {
            return null;
        }
        if (NULL_CACHE_VALUE.equals(cached)) {
            throw new BusinessException(ErrorCode.TEMPLATE_NOT_FOUND);
        }
        try {
            return JSON.parseObject(cached, type);
        } catch (Exception e) {
            log.warn("模板缓存反序列化失败，回源重建：key={}", key, e);
            return null;
        }
    }

    private <T> T loadFromDbAndWriteCache(
            String templateNo,
            String key,
            Function<CouponTemplate, T> mapper
    ) {
        CouponTemplate template = couponTemplateMapper.selectOne(
                new LambdaQueryWrapper<CouponTemplate>()
                        .eq(CouponTemplate::getTemplateNo, templateNo)
        );
        if (template == null) {
            writeCacheSafely(key, NULL_CACHE_VALUE, NULL_CACHE_TTL);
            throw new BusinessException(ErrorCode.TEMPLATE_NOT_FOUND);
        }

        T dto = mapper.apply(template);
        Duration jitterTtl = DETAIL_CACHE_TTL.plusSeconds(
                ThreadLocalRandom.current().nextInt(120)
        );
        writeCacheSafely(key, JSON.toJSONString(dto), jitterTtl);
        return dto;
    }

    private void writeCacheSafely(String key, String value, Duration ttl) {
        try {
            stringRedisTemplate.opsForValue().set(key, value, ttl);
        } catch (DataAccessException e) {
            log.warn("写入模板缓存失败（不影响本次返回）：key={}", key, e);
        }
    }

    private void evictCacheSafely(String key, String templateNo) {
        for (int attempt = 1; attempt <= 2; attempt++) {
            try {
                stringRedisTemplate.delete(key);
                return;
            } catch (DataAccessException e) {
                log.warn("删除模板缓存失败（第{}次尝试）：templateNo={}, key={}", attempt, templateNo, key, e);
            }
        }
        log.error("删除模板缓存最终失败，等待TTL过期或人工清理：templateNo={}, key={}", templateNo, key);
    }

    private <T> T awaitInFlight(CompletableFuture<T> future) {
        try {
            return future.get(SINGLEFLIGHT_WAIT_SECONDS, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("等待模板详情查询结果时被中断", e);
        } catch (TimeoutException e) {
            throw new IllegalStateException("等待模板详情查询结果超时", e);
        } catch (ExecutionException e) {
            Throwable cause = e.getCause();
            if (cause instanceof RuntimeException runtimeEx) {
                throw runtimeEx;
            }
            if (cause instanceof Error error) {
                throw error;
            }
            throw new IllegalStateException("模板详情查询失败", cause);
        }
    }

    private TemplateResponse toResponse(CouponTemplate template){
        TemplateResponse resp = new TemplateResponse();
        resp.setTemplateNo(template.getTemplateNo());
        resp.setName(template.getName());
        resp.setTotalQuantity(template.getTotalQuantity());
        resp.setIssuedQuantity(template.getIssuedQuantity());
        resp.setValidStart(template.getValidStart());
        resp.setValidEnd(template.getValidEnd());
        resp.setStatus(template.getStatus());
        return resp;
    }

    private TemplateClaimMeta toClaimMeta(CouponTemplate template){
        TemplateClaimMeta meta = new TemplateClaimMeta();
        meta.setId(template.getId());
        meta.setTemplateNo(template.getTemplateNo());
        meta.setStatus(template.getStatus());
        meta.setValidStart(template.getValidStart());
        meta.setValidEnd(template.getValidEnd());
        return meta;
    }

    private String generateTemplateNo(){
        return "T" + System.currentTimeMillis()
                + String.format("%04d", ThreadLocalRandom.current().nextInt(10000));
    }

    private CouponTemplate getTemplateByNo(String templateNo){
        CouponTemplate template = couponTemplateMapper.selectOne(
                new LambdaQueryWrapper<CouponTemplate>()
                        .eq(CouponTemplate::getTemplateNo, templateNo)
        );
        if(template == null){
            throw new BusinessException(ErrorCode.TEMPLATE_NOT_FOUND);
        }
        return template;
    }

    @jakarta.annotation.Resource
    private com.campus.coupon.coupon.service.impl.ClaimReviews claimReviews;

    private void changeStock(Long id, String operation, int quantity, String epoch) {
        var script = org.springframework.data.redis.core.script.RedisScript.of(
                new org.springframework.core.io.ClassPathResource("lua/claim_stock.lua"), Long.class);
        Long changed;
        try {
            changed = stringRedisTemplate.execute(script, java.util.List.of(CouponRedisKeys.stockKey(id),
                    CouponRedisKeys.epoch(id)), operation, Integer.toString(quantity), epoch);
        } catch (DataAccessException e) {
            claimReviews.pause();
            throw e;
        }
        if (!Long.valueOf(1).equals(changed)) {
            claimReviews.pause();
            log.error("Stock update refused after DB commit, reconcile template {}", id);
        }
    }
}
