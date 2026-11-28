"""Nomes públicos das tools e do resource MCP (parte do contrato com o cliente)."""

from __future__ import annotations

from typing import Final

TOOL_ACCOUNT_STATE: Final = "get_creator_account_state"
TOOL_RELEASE_EVENTS: Final = "get_app_release_and_events"
TOOL_BRAND_SLA: Final = "get_brand_affiliation_sla"
TOOL_POLICY_SEARCH: Final = "search_policies_and_clusters"
POLICY_RESOURCE_URI: Final = "youshop://policies/current"

ALL_TOOLS: Final = (TOOL_ACCOUNT_STATE, TOOL_RELEASE_EVENTS, TOOL_BRAND_SLA, TOOL_POLICY_SEARCH)
