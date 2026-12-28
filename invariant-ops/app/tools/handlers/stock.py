from app.services.stock_diagnosis_service import StockDiagnosisService
def create_diagnose_stock_handler(service: StockDiagnosisService):
	async def diagnosis_stock(template_no: str) -> dict:
		result = await service.diagnose(template_no)
		if result.status == "FAILED":
			raise RuntimeError(result.error_message or "库存诊断失败")
		return result.model_dump(mode = "json")
	return diagnosis_stock
