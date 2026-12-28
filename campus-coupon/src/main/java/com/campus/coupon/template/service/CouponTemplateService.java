package com.campus.coupon.template.service;

import com.campus.coupon.common.PageResponse;
import com.campus.coupon.template.dto.StockResponse;
import com.campus.coupon.template.dto.TemplateClaimMeta;
import com.campus.coupon.template.dto.TemplateCreateRequest;
import com.campus.coupon.template.dto.TemplateResponse;

public interface CouponTemplateService {
    String createTemplate(TemplateCreateRequest request);

    TemplateResponse getByTemplateNo(String TemplateNo);

    TemplateClaimMeta getClaimMetaByTemplateNo(String templateNo);

    PageResponse<TemplateResponse> pageList(Long current, Long size);

    void updateTemplate(String templateNo, TemplateCreateRequest request);

    StockResponse getStock(String templateNo);
}
