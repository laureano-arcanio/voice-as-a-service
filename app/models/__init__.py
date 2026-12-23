"""Modelos ORM. Importar este paquete registra todas las tablas en Base.metadata
(Alembic y create_schema lo necesitan)."""
from .agent_tests import AgentTestCase, AgentTestRun
from .agents import Agent, AgentVersion
from .billing import BillingPayment, Subscription
from .call_links import CallLink
from .calls import ACTIVE_CALL_STATUSES, BlockedNumber, CallMode, CallRing, CallRow, CallStatus, UserPresence
from .campaigns import (
    Campaign,
    CampaignCallback,
    CampaignContact,
    Contact,
    ContactOptout,
)
from .contact import ContactRequest
from .conversations import ConversationRow
from .handoff import Event, HandoffArea, HandoffAreaMember, HandoffLeg, PhoneNumberMember, TeamMember
from .inference import InferenceModel, InferenceServer, InferenceServerClient
from .knowledge import (
    KnowledgeBase,
    KnowledgeEntry,
    KnowledgeGap,
    KnowledgeGapConversation,
    KnowledgeMedia,
    KnowledgeSearchMinute,
)
from .legal import ConsumerRequest, LegalAcceptance
from .llm import LlmConnection
from .media import ConversationMedia, WaMediaUpload
from .oauth import McpToolUsage, OAuthClient, OAuthCode, OAuthGrant, OAuthToken
from .tenancy import (
    ApiKey,
    ApiRequest,
    StudioItem,
    ApiUsageDaily,
    Client,
    ClientBranding,
    ClientLimitAdjustment,
    PhoneNumber,
    Role,
    Tier,
    User,
)
from .tools import AgentSecret, ClientSecret, ClientTool, Credential, ToolRun, ToolVersion
from .web_chat import WebChat, WebWidget
from .whatsapp import (
    WaAccount,
    WaAccountStatusLog,
    WaMessage,
    WaQrAuth,
    WaRoute,
    WaThread,
)

__all__ = [
    "ACTIVE_CALL_STATUSES",
    "Agent",
    "AgentTestCase",
    "AgentTestRun",
    "AgentSecret",
    "AgentVersion",
    "ApiKey",
    "ApiRequest",
    "StudioItem",
    "ApiUsageDaily",
    "BillingPayment",
    "BlockedNumber",
    "CallLink",
    "CallMode",
    "CallRing",
    "CallRow",
    "CallStatus",
    "Campaign",
    "CampaignCallback",
    "CampaignContact",
    "Client",
    "ClientSecret",
    "ClientTool",
    "Credential",
    "ClientBranding",
    "ClientLimitAdjustment",
    "ConsumerRequest",
    "Contact",
    "ContactOptout",
    "ContactRequest",
    "ConversationMedia",
    "ConversationRow",
    "Event",
    "HandoffArea",
    "HandoffAreaMember",
    "HandoffLeg",
    "InferenceModel",
    "InferenceServer",
    "InferenceServerClient",
    "KnowledgeBase",
    "KnowledgeEntry",
    "KnowledgeGap",
    "KnowledgeGapConversation",
    "KnowledgeMedia",
    "KnowledgeSearchMinute",
    "LegalAcceptance",
    "LlmConnection",
    "OAuthClient",
    "OAuthCode",
    "McpToolUsage",
    "OAuthGrant",
    "OAuthToken",
    "PhoneNumber",
    "PhoneNumberMember",
    "Role",
    "Subscription",
    "TeamMember",
    "Tier",
    "ToolRun",
    "ToolVersion",
    "User",
    "UserPresence",
    "WaAccount",
    "WaAccountStatusLog",
    "WaMediaUpload",
    "WaMessage",
    "WaQrAuth",
    "WaRoute",
    "WaThread",
    "WebChat",
    "WebWidget",
]
