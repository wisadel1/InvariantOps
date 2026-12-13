from app.harness.registry import ToolRegistry
from app.schemas.tool_args import DiagnoseStockArgs
from app.services.stock_diagnosis_service import StockDiagnosisService
from app.tools.handlers.stock import create_diagnose_stock_handler
from app.tools.schemas import DIAGNOSE_STOCK_TOOL


def register_stock_tools(registry: ToolRegistry, diagnosis_service: StockDiagnosisService) -> None:
	handler = create_diagnose_stock_handler(diagnosis_service)
	registry.register(
		DIAGNOSE_STOCK_TOOL["name"],
	    handler,
		DiagnoseStockArgs,
		DIAGNOSE_STOCK_TOOL["description"],
	)
	
	