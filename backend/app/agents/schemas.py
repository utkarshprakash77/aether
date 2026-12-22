"""Typed agent I/O. Every agent output is validated by Pydantic before it enters shared workflow state."""
from __future__ import annotations
from typing import Literal, Any
from pydantic import BaseModel, Field

RiskClass = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]


class Pattern(BaseModel):
    kind: str; detail: str; severity: Literal["info", "warn", "alert"] = "info"


class IntelOutput(BaseModel):
    txn_id: str; summary: str
    patterns: list[Pattern] = []; duplicates: list[dict] = []
    spend_profile: dict[str, Any] = {}; amount_percentile: float | None = None; insights: list[str] = []


class FraudOutput(BaseModel):
    txn_id: str; fraud_probability: float = Field(ge=0, le=1); risk_class: RiskClass
    triggered_indicators: list[dict] = []; confidence: float = Field(ge=0, le=1); uncertainty: float = Field(ge=0, le=1)
    recommended_action: str; shap_top: list[dict] = []; anomaly_score: float; model_version: str
    narrative: str; narrative_source: Literal["llm", "template"]; consistent_with_stored: bool | None = None


class RiskOutput(BaseModel):
    customer_id: int; customer_risk_level: RiskClass; alerts_30d: int; max_prob_30d: float
    cluster: dict[str, Any] = {}; pattern_change: dict[str, Any] = {}; investigate: bool; rationale: list[str] = []


class ProposedAction(BaseModel):
    action: str; sensitive: bool; requires: Literal["standard", "sensitive"] = "standard"; detail: str = ""


class DecisionOutput(BaseModel):
    disposition: str; priority: Literal["P1", "P2", "P3", "P4"]; proposed_actions: list[ProposedAction] = []
    case_id: int | None = None; approval_ids: list[int] = []


class AgentMessage(BaseModel):
    sender: str; recipient: str; kind: str; payload: dict[str, Any]; ts: str
