package com.campus.coupon;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

import java.util.TimeZone;

@SpringBootApplication
@MapperScan("com.campus.coupon.**.mapper")
@EnableScheduling
public class CouponApplication {
    public static void main(String[] args) {
        // ADR-012: enforce unified UTC default timezone across JVM, JDBC, and business/audit timestamps.
        TimeZone.setDefault(TimeZone.getTimeZone("UTC"));
        SpringApplication.run(CouponApplication.class, args);
    }
}
