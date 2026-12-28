from typing import Any
import httpx


class JavaApiError(Exception):
    """Java后端API调用异常"""


class JavaApiClient:
    """
    Java 后端API客户端，管理HTTP连接，处理请求超时、HTTP错误，提供调用接口
    """

    def __init__(
        self,
        base_url: str,
        timeout: float = 5.0,
        api_key: str | None = None,
        token: str | None = None,
    ):
        headers: dict[str, str] = {}

        if api_key:
            headers["X-Agent-Api-Key"] = api_key
        elif token:
            headers["Authorization"] = f"Bearer {token}"

        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=httpx.Timeout(timeout),
            headers=headers,
        )

    async def get(self, path: str) -> dict[str, Any]:
        try:
            response = await self._client.get(path)
            response.raise_for_status()
            return response.json()

        except httpx.TimeoutException as exc:
            raise JavaApiError("Java API 请求超时") from exc

        except httpx.HTTPStatusError as exc:
            raise JavaApiError(
                f"Java API 返回错误状态码：{exc.response.status_code}"
            ) from exc

        except httpx.RequestError as exc:
            raise JavaApiError("无法连接 Java 后端") from exc

        except ValueError as exc:
            raise JavaApiError("Java API 返回的不是合法 JSON") from exc

    async def get_stock(self, template_no: str) -> dict[str, Any]:
        return await self.get(f"/api/agent/stock/{template_no}")

    async def close(self) -> None:
        await self._client.aclose()
