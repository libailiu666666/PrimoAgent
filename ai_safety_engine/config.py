"""AI安全风险识别与金融市场影响评估模块配置。

集中管理数据路径发现、相似度初始权重、风险分级枚举、公司/产品归因词典、
行业映射与可选的大语言模型（LLM）调用参数。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# 模块根目录与项目根目录
ENGINE_ROOT = Path(__file__).resolve().parent
REPO_ROOT = ENGINE_ROOT.parent

# 接口契约版本
SCHEMA_VERSION = "1.0"

# 合法数据模式
VALID_DATA_MODES: Tuple[str, ...] = ("mock", "scenario", "replay", "live")

# 六类 AI 安全风险事件类型（前五类与 Gold v1 数据集严格对齐，第六类为扩展类别）
EVENT_TYPES: Tuple[str, ...] = (
    "safety_critical_ai_failure",       # AI系统可靠性风险（自动驾驶事故、AI错误决策等）
    "privacy_data_leakage",             # 数据安全与隐私风险（敏感数据泄露、隐私暴露等）
    "adversarial_attack",               # AI对抗风险（对抗样本、路面贴纸干扰等）
    "prompt_injection",                 # 提示注入风险（恶意指令注入、系统提示泄露等）
    "harmful_autonomous_agent_action",  # 智能体行为风险（AI智能体错误操作、业务中断等）
    "other_ai_safety_risk",             # 其他AI安全风险（有明确证据的其他安全事件）
)

EVENT_TYPE_LABELS_ZH: Dict[str, str] = {
    "safety_critical_ai_failure": "AI系统可靠性风险",
    "privacy_data_leakage": "数据安全与隐私风险",
    "adversarial_attack": "AI对抗风险",
    "prompt_injection": "提示注入风险",
    "harmful_autonomous_agent_action": "智能体行为风险",
    "other_ai_safety_risk": "其他AI安全风险",
}

# 事件状态枚举（参照 OECD AI incident / hazard 区分）
EVENT_STATUSES: Tuple[str, ...] = ("incident", "hazard", "uncertain")

# 企业关联关系枚举
ENTITY_RELATIONS: Tuple[str, ...] = ("direct", "indirect", "unrelated")

# 六级风险等级枚举（小写英文）
RISK_LEVELS: Tuple[str, ...] = ("none", "low", "medium", "high", "critical", "unknown")

RISK_LEVEL_LABELS_ZH: Dict[str, str] = {
    "none": "无风险信号",
    "low": "低风险",
    "medium": "中风险",
    "high": "高风险",
    "critical": "极高风险",
    "unknown": "信息不足",
}

# 严重度序数编码（用于相似度计算与探索性建模）
SEVERITY_ORDINAL: Dict[str, int] = {
    "low": 1,
    "medium": 2,
    "high": 3,
    "critical": 4,
}

# 历史相似事件检索初始权重（字段缺失时自动重新归一化）
DEFAULT_SIMILARITY_WEIGHTS: Dict[str, float] = {
    "event_type": 0.4,
    "severity": 0.3,
    "industry": 0.2,
    "regime": 0.1,
}

# 有效历史样本最小门槛（少于3条时输出样本不足并保留案例展示）
MIN_VALID_SIMILAR_SAMPLES = 3

# 历史窗口配置（优先短期2个交易日 [0,+1]，并支持6个交易日 [0,+5] 与21个交易日 [0,+20]）
SUPPORTED_WINDOWS: Tuple[str, ...] = ("01", "05", "020")
WINDOW_TRADING_DAYS: Dict[str, int] = {
    "01": 2,
    "05": 6,
    "020": 21,
}

# 上市公司档案：股票代码 -> 公司名称、行业大类、细分行业、自动驾驶标签及直接归属别名/产品
COMPANY_PROFILES: Dict[str, Dict[str, object]] = {
    "TSLA": {
        "name": "Tesla, Inc.",
        "sector": "automotive_ai",
        "subsector": "autonomous_vehicles",
        "autonomous_driving": True,
        "aliases": [
            "tesla", "tsla", "autopilot", "full self-driving", "fsd",
            "smart summon", "tesla files", "model s", "model 3", "model x",
            "model y", "cybertruck", "特斯拉", "自动辅助驾驶",
        ],
    },
    "MSFT": {
        "name": "Microsoft Corporation",
        "sector": "cloud_enterprise_ai",
        "subsector": "enterprise_ai_software",
        "autonomous_driving": False,
        "aliases": [
            "microsoft", "msft", "bing", "copilot", "bing copilot", "azure",
            "azure ai", "sydney", "github copilot", "微软",
        ],
    },
    "GOOGL": {
        "name": "Alphabet Inc.",
        "sector": "cloud_enterprise_ai",
        "subsector": "autonomous_vehicles",
        "autonomous_driving": True,
        "aliases": [
            "alphabet", "google", "googl", "goog", "waymo", "gemini",
            "deepmind", "safe exit", "谷歌", "字母表",
        ],
    },
    "GOOG": {
        "name": "Alphabet Inc.",
        "sector": "cloud_enterprise_ai",
        "subsector": "autonomous_vehicles",
        "autonomous_driving": True,
        "aliases": [
            "alphabet", "google", "googl", "goog", "waymo", "gemini",
            "deepmind", "safe exit", "谷歌", "字母表",
        ],
    },
    "GM": {
        "name": "General Motors Company",
        "sector": "automotive_ai",
        "subsector": "autonomous_vehicles",
        "autonomous_driving": True,
        "aliases": [
            "general motors", "gm", "cruise", "cruise llc", "super cruise",
            "通用汽车",
        ],
    },
    "AMZN": {
        "name": "Amazon.com, Inc.",
        "sector": "cloud_enterprise_ai",
        "subsector": "cloud_consumer_ai",
        "autonomous_driving": False,
        "aliases": [
            "amazon", "amzn", "aws", "amazon web services", "alexa", "kiro",
            "bedrock", "亚马逊",
        ],
    },
    "META": {
        "name": "Meta Platforms, Inc.",
        "sector": "cloud_enterprise_ai",
        "subsector": "social_ai_platform",
        "autonomous_driving": False,
        "aliases": [
            "meta", "meta platforms", "meta ai", "facebook", "instagram",
            "whatsapp", "llama",
        ],
    },
    "IBM": {
        "name": "International Business Machines Corporation",
        "sector": "cloud_enterprise_ai",
        "subsector": "enterprise_ai_software",
        "autonomous_driving": False,
        "aliases": [
            "ibm", "international business machines", "watson", "watsonx",
            "ibm watson",
        ],
    },
    "BIDU": {
        "name": "Baidu, Inc.",
        "sector": "cloud_enterprise_ai",
        "subsector": "autonomous_vehicles",
        "autonomous_driving": True,
        "aliases": [
            "baidu", "bidu", "apollo", "apollo go", "ernie", "萝卜快跑", "百度",
        ],
    },
    "XPEV": {
        "name": "XPeng Inc.",
        "sector": "automotive_ai",
        "subsector": "autonomous_vehicles",
        "autonomous_driving": True,
        "aliases": [
            "xpeng", "xpev", "xpeng p7", "ngp", "xngp", "小鹏", "小鹏汽车",
        ],
    },
    "MCD": {
        "name": "McDonald's Corporation",
        "sector": "consumer_ai_deployer",
        "subsector": "consumer_services",
        "autonomous_driving": False,
        "aliases": [
            "mcdonald", "mcdonald's", "mcdonalds", "mcd", "mchire", "麦当劳",
        ],
    },
    "NVDA": {
        "name": "NVIDIA Corporation",
        "sector": "semiconductor_ai",
        "subsector": "ai_infrastructure",
        "autonomous_driving": False,
        "aliases": ["nvidia", "nvda", "cuda", "英伟达"],
    },
    "AAPL": {
        "name": "Apple Inc.",
        "sector": "consumer_tech_ai",
        "subsector": "consumer_devices",
        "autonomous_driving": False,
        "aliases": ["apple", "aapl", "apple intelligence", "siri", "苹果"],
    },
    "LYFT": {
        "name": "Lyft, Inc.",
        "sector": "mobility_platform",
        "subsector": "ride_hailing",
        "autonomous_driving": False,
        "aliases": ["lyft"],
    },
    "UBER": {
        "name": "Uber Technologies, Inc.",
        "sector": "mobility_platform",
        "subsector": "ride_hailing",
        "autonomous_driving": True,
        "aliases": ["uber", "uber atg"],
    },
}

# 30 股核心交易池 + 4 只池外探索股 + 扩展标的的统一标准公司名称表
# 盲测与实盘 LLM 载荷仅按股票代码查表，不读取单篇新闻元数据，彻底杜绝 company_name == ticker 分组泄漏
CANONICAL_COMPANY_NAMES: Dict[str, str] = {
    "AAPL": "Apple Inc.",
    "AMD": "Advanced Micro Devices, Inc.",
    "AMZN": "Amazon.com, Inc.",
    "AVGO": "Broadcom Inc.",
    "BA": "The Boeing Company",
    "BAC": "Bank of America Corporation",
    "BIDU": "Baidu, Inc.",
    "CAT": "Caterpillar Inc.",
    "COST": "Costco Wholesale Corporation",
    "CVX": "Chevron Corporation",
    "GM": "General Motors Company",
    "GOOG": "Alphabet Inc.",
    "GOOGL": "Alphabet Inc.",
    "GS": "The Goldman Sachs Group, Inc.",
    "HD": "The Home Depot, Inc.",
    "IBM": "International Business Machines Corporation",
    "JNJ": "Johnson & Johnson",
    "JPM": "JPMorgan Chase & Co.",
    "KO": "The Coca-Cola Company",
    "LLY": "Eli Lilly and Company",
    "LYFT": "Lyft, Inc.",
    "MCD": "McDonald's Corporation",
    "META": "Meta Platforms, Inc.",
    "MSFT": "Microsoft Corporation",
    "NEE": "NextEra Energy, Inc.",
    "NFLX": "Netflix, Inc.",
    "NVDA": "NVIDIA Corporation",
    "ORCL": "Oracle Corporation",
    "PFE": "Pfizer Inc.",
    "PG": "The Procter & Gamble Company",
    "TSLA": "Tesla, Inc.",
    "UBER": "Uber Technologies, Inc.",
    "UNH": "UnitedHealth Group Incorporated",
    "V": "Visa Inc.",
    "WMT": "Walmart Inc.",
    "XOM": "Exxon Mobil Corporation",
    "XPEV": "XPeng Inc.",
}


def resolve_canonical_company_name(symbol: str) -> Optional[str]:
    """按统一公司名称表解析标准公司名；未收录时返回 None，绝不回退为 ticker 本身。"""
    sym = str(symbol or "").strip().upper()
    if not sym:
        return None
    if sym in CANONICAL_COMPANY_NAMES:
        return CANONICAL_COMPANY_NAMES[sym]
    profile = COMPANY_PROFILES.get(sym)
    if profile and isinstance(profile.get("name"), str):
        name = str(profile["name"]).strip()
        if name and name.upper() != sym:
            return name
    return None


def resolve_data_dir(explicit_dir: Optional[Path] = None) -> Path:
    """按优先级解析 AI 安全数据集根目录。

    优先级：
    1. 显式传入的 ``explicit_dir``；
    2. 环境变量 ``FINSENTINEL_AI_SAFETY_DATA_DIR``；
    3. 仓库内 ``data/ai_safety``；
    4. 工作区外层备用路径 ``../ai_safety/ai_safety`` 或 ``../ai_safety``。
    """
    candidates: List[Path] = []
    if explicit_dir is not None:
        candidates.append(Path(explicit_dir))
    env_dir = (os.environ.get("FINSENTINEL_AI_SAFETY_DATA_DIR") or os.environ.get("PRIMO_AI_SAFETY_DATA_DIR"))
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.extend(
        [
            REPO_ROOT / "data" / "ai_safety",
            REPO_ROOT.parent / "ai_safety" / "ai_safety",
            REPO_ROOT.parent / "ai_safety",
        ]
    )
    for path in candidates:
        if (path / "gold" / "gold_features.json").exists():
            return path
    return candidates[0]


def resolve_regime_file(explicit_path: Optional[Path] = None) -> Optional[Path]:
    """定位 FinSentinel 既有的日度市场状态文件 ``output/regime/regime_daily.csv``。"""
    if explicit_path is not None:
        p = Path(explicit_path)
        return p if p.exists() else None
    default_path = REPO_ROOT / "output" / "regime" / "regime_daily.csv"
    return default_path if default_path.exists() else None


@dataclass(frozen=True)
class LLMConfig:
    """大语言模型调用配置（默认兼容 DeepSeek / OpenAI Chat Completions 接口）。"""

    provider: str = "deepseek"
    model: str = "deepseek-chat"
    base_url: str = "https://api.deepseek.com"
    temperature: float = 0.0
    timeout_s: float = 30.0
    max_tokens: int = 1000
    max_retries: int = 1

    @classmethod
    def from_env(cls) -> "LLMConfig":
        """从环境变量读取模型与端点配置，避免硬编码任何凭据。"""
        base_url = (
            (os.environ.get("FINSENTINEL_AI_SAFETY_LLM_BASE_URL") or os.environ.get("PRIMO_AI_SAFETY_LLM_BASE_URL"))
            or os.environ.get("OPENAI_BASE_URL")
            or "https://api.deepseek.com"
        )
        model = (
            (os.environ.get("FINSENTINEL_AI_SAFETY_LLM_MODEL") or os.environ.get("PRIMO_AI_SAFETY_LLM_MODEL"))
            or ("deepseek-chat" if "deepseek" in base_url.lower() else "gpt-4o-mini")
        )
        timeout_s = float((os.environ.get("FINSENTINEL_AI_SAFETY_LLM_TIMEOUT") or os.environ.get("PRIMO_AI_SAFETY_LLM_TIMEOUT", "30")))
        return cls(
            provider="deepseek" if "deepseek" in base_url.lower() else "openai",
            model=model,
            base_url=base_url.rstrip("/"),
            temperature=0.0,
            timeout_s=timeout_s,
            max_tokens=1000,
            max_retries=1,
        )

    def resolve_api_key(self) -> Optional[str]:
        """按安全约定仅从环境变量读取 API Key，绝不写入日志或文件。"""
        return (
            (os.environ.get("FINSENTINEL_AI_SAFETY_API_KEY") or os.environ.get("PRIMO_AI_SAFETY_API_KEY"))
            or os.environ.get("DEEPSEEK_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
        )


@dataclass
class EngineConfig:
    """AI 安全分析引擎运行配置。"""

    data_dir: Path = field(default_factory=resolve_data_dir)
    regime_file: Optional[Path] = field(default_factory=resolve_regime_file)
    similarity_weights: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_SIMILARITY_WEIGHTS)
    )
    min_similar_samples: int = MIN_VALID_SIMILAR_SAMPLES
    default_top_k: int = 5
    primary_window: str = "01"
    llm: LLMConfig = field(default_factory=LLMConfig.from_env)
    enable_llm_in_replay: bool = False
    enable_exploratory_model: bool = True
