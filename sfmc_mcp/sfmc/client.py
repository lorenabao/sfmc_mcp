from __future__ import annotations

import time
from typing import Any, Optional

import httpx

from ..config.settings import get_settings


class SfmcClient:
    """
    SFMC client (REST + SOAP) used by MCP tools.

    Auth:
      POST {sfmc_auth_base_uri}/v2/token

    REST base (preferred):
      token response -> rest_instance_url
      fallback -> Settings.sfmc_rest_base_uri (if provided)

    SOAP base (preferred):
      token response -> soap_instance_url
      fallback -> Settings.sfmc_soap_base_uri (if provided)

    Notes:
    - Metadata-only enforcement is done at tool/guardrails level.
    """

    def __init__(self) -> None:
        self.settings = get_settings()

        self._access_token: Optional[str] = None
        self._expires_at: float = 0.0

        # discovered from token response
        self._rest_instance_url: Optional[str] = None
        self._soap_instance_url: Optional[str] = None

        self._http = httpx.AsyncClient(timeout=httpx.Timeout(30.0))

    async def aclose(self) -> None:
        await self._http.aclose()

    # ----------------------------
    # Auth
    # ----------------------------
    async def _ensure_token(self) -> str:
        now = time.time()
        if self._access_token and now < (self._expires_at - 30):
            return self._access_token

        token_url = f"{self.settings.sfmc_auth_base_uri.rstrip('/')}/v2/token"
        payload: dict[str, Any] = {
            "grant_type": "client_credentials",
            "client_id": self.settings.sfmc_client_id,
            "client_secret": self.settings.sfmc_client_secret,
        }
        if self.settings.sfmc_account_id:
            payload["account_id"] = self.settings.sfmc_account_id

        r = await self._http.post(token_url, json=payload)
        r.raise_for_status()
        data = r.json()

        self._access_token = data["access_token"]
        expires_in = int(data.get("expires_in", 1200))
        self._expires_at = now + expires_in

        # Prefer discovery from token response (standard SFMC behavior)
        rest_url = data.get("rest_instance_url") or data.get("rest_instance_url".upper())
        soap_url = data.get("soap_instance_url") or data.get("soap_instance_url".upper())

        if isinstance(rest_url, str) and rest_url.strip():
            self._rest_instance_url = rest_url.rstrip("/")
        if isinstance(soap_url, str) and soap_url.strip():
            self._soap_instance_url = soap_url.rstrip("/")

        return self._access_token

    async def _headers_json(self) -> dict[str, str]:
        token = await self._ensure_token()
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    # ----------------------------
    # REST
    # ----------------------------
    def _rest_base(self) -> str:
        if self._rest_instance_url:
            return self._rest_instance_url
        if self.settings.sfmc_rest_base_uri:
            return self.settings.sfmc_rest_base_uri.rstrip("/")
        raise RuntimeError(
            "REST base URI is unknown. SFMC token did not return rest_instance_url "
            "and SFMC_REST_BASE_URI is not set."
        )

    async def rest_get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._rest_base()}/{path.lstrip('/')}"
        r = await self._http.get(url, headers=await self._headers_json(), params=params)
        r.raise_for_status()
        return {"status_code": r.status_code, "json": r.json()}

    # ----------------------------
    # SOAP
    # ----------------------------
    def _soap_endpoint(self) -> str:
        base = None
        if self._soap_instance_url:
            base = self._soap_instance_url
        elif self.settings.sfmc_soap_base_uri:
            base = self.settings.sfmc_soap_base_uri.rstrip("/")

        if not base:
            raise RuntimeError(
                "SOAP base URI is unknown. SFMC token did not return soap_instance_url "
                "and SFMC_SOAP_BASE_URI is not set."
            )

        # allow passing either "...soap.marketingcloudapis.com" or full ".../Service.asmx"
        if base.lower().endswith("service.asmx"):
            return base
        return base + "/Service.asmx"

    async def soap_post(self, soap_action: str, xml_body: str) -> dict[str, Any]:
        """
        Low-level SOAP POST. Returns raw XML text.
        """
        token = await self._ensure_token()
        headers = {
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": soap_action,
        }

        r = await self._http.post(
            self._soap_endpoint(),
            content=xml_body.encode("utf-8"),
            headers=headers,
        )
        r.raise_for_status()
        return {"status_code": r.status_code, "xml": r.text}

    async def soap_retrieve(
        self,
        object_type: str,
        props: list[str],
        filter_xml: str | None = None,
    ) -> dict[str, Any]:
        """
        Minimal SOAP Retrieve wrapper (Partner API).
        Supports SimpleFilterPart / ComplexFilterPart.
        """
        props_xml = "\n".join(f"<Properties>{p}</Properties>" for p in props)

        # ClientIDs for MID scoping
        client_id_block = ""
        if self.settings.sfmc_account_id:
            client_id_block = f"""
    <ClientIDs>
    <ClientID>{self.settings.sfmc_account_id}</ClientID>
    </ClientIDs>
    """.strip()

        def _normalize_filter(filter_fragment: str) -> str:
            f = (filter_fragment or "").strip()
            if not f:
                return ""

            # If already a <Filter ...>...</Filter>, keep it
            if f.lstrip().startswith("<Filter"):
                return f

            # If user passed <SimpleFilterPart>...</SimpleFilterPart>, unwrap and apply xsi:type
            if f.startswith("<SimpleFilterPart") and f.endswith("</SimpleFilterPart>"):
                inner = f[len("<SimpleFilterPart>") : -len("</SimpleFilterPart>")].strip()
                return f'<Filter xsi:type="SimpleFilterPart">{inner}</Filter>'

            # If user passed <ComplexFilterPart>...</ComplexFilterPart>, unwrap and apply xsi:type
            if f.startswith("<ComplexFilterPart") and f.endswith("</ComplexFilterPart>"):
                inner = f[len("<ComplexFilterPart>") : -len("</ComplexFilterPart>")].strip()
                return f'<Filter xsi:type="ComplexFilterPart">{inner}</Filter>'

            # Otherwise assume inner filter nodes (<Property>...</Property> etc.)
            return f'<Filter xsi:type="SimpleFilterPart">{f}</Filter>'

        filter_block = _normalize_filter(filter_xml)

        body = f"""<?xml version="1.0" encoding="UTF-8"?>
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"
                xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
    <s:Header>
        <fueloauth xmlns="http://exacttarget.com">{await self._ensure_token()}</fueloauth>
    </s:Header>
    <s:Body>
        <RetrieveRequestMsg xmlns="http://exacttarget.com/wsdl/partnerAPI">
        <RetrieveRequest>
            {client_id_block}
            <ObjectType>{object_type}</ObjectType>
            {props_xml}
            {filter_block}
        </RetrieveRequest>
        </RetrieveRequestMsg>
    </s:Body>
    </s:Envelope>
    """.strip()

        return await self.soap_post("Retrieve", body)
