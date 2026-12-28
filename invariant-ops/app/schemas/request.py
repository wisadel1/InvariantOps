from pydantic import BaseModel, Field

class ChatRequest(BaseModel):
	user_id: int = Field(
		gt = 0,
		description = "用户唯一标识"
	)
	
	session_id: str = Field(
		min_length = 1,
		description = "当前会话标识"
	)
	
	message: str = Field(
		min_length = 1,
		max_length = 2000,
		description = "用户发送给Agent的消息"
	)
	