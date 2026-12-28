from dataclasses import Field
from typing import Literal

from pydantic import BaseModel, Field


class IntentResult(BaseModel):
	intent: Literal[
		"coupon_stock_query",
		"order_query",
		"user_coupon_query",
		"coupon_statistics",
		"general_chat",
		"unknown"
	] = Field(
		description = "识别出的用户意图"
	)
	
	reason: str = Field(
		description = "判断该意图的简短理由"
	)