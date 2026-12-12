import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

@dataclass
class ChannelProfile:
    handle: str
    display_name: str
    niche: str
    logo_filename: str = "logo_ai.png"
    subreddits: List[str] = field(default_factory=list)
    default_hashtags: List[str] = field(default_factory=list)
    cta_link: str = ""
    brand_color: str = "#CCFF00"
    avatar_initials: str = "OC"
    profile_pic_url: Optional[str] = None
    middle_brand_name: str = ""
    logo_path: Optional[str] = None

    def __post_init__(self):
        if not self.middle_brand_name:
            self.middle_brand_name = (self.display_name or self.handle.lstrip("@")).strip().upper()

CHANNELS: Dict[str, ChannelProfile] = {
    "quantum": ChannelProfile(
        handle="@uncover.quantum",
        display_name="UncoverQuantum",
        niche="Quantum Computing, Modern Physics & Deep Tech",
        logo_filename="logo_quantum.png",
        subreddits=["physicsgifs", "QuantumComputing", "educationalgifs", "Physics"],
        default_hashtags=["#quantumphysics", "#quantumcomputing", "#physicsfacts", "#science", "#deeptech", "#techinnovation"],
        cta_link="bit.ly/free-ai-newsletter"
    ),
    "robotics": ChannelProfile(
        handle="@uncover.robotics",
        display_name="UncoverRobotics",
        niche="Humanoid Robotics, Automation & Embodied AI",
        logo_filename="logo_robotics.png",
        subreddits=["robotics", "automation", "Cyberpunk", "technology"],
        default_hashtags=["#robotics", "#humanoidrobot", "#automation", "#ai", "#engineering", "#futuretech"],
        cta_link="bit.ly/free-ai-newsletter"
    ),
    "ai": ChannelProfile(
        handle="@uncover.ai",
        display_name="UncoverAI",
        niche="Artificial Intelligence, Machine Learning & Generative Tech",
        logo_filename="logo_ai.png",
        subreddits=["artificial", "MachineLearning", "singularity", "OpenAI"],
        default_hashtags=["#artificialintelligence", "#machinelearning", "#genai", "#ainews", "#futuretrends"],
        cta_link="bit.ly/free-ai-newsletter"
    )
}

def _resolve_public_base_url() -> str:
    explicit = (os.getenv("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    render_url = (os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if render_url:
        return render_url
    railway_domain = (os.getenv("RAILWAY_PUBLIC_DOMAIN") or "").strip().strip("/")
    if railway_domain:
        return f"https://{railway_domain}" if not railway_domain.startswith("http") else railway_domain
    return "http://localhost:8000"


class Settings:
    BASE_DIR = BASE_DIR
    STORAGE_DIR = Path(os.getenv("OCTOPUS_STORAGE_DIR", str(BASE_DIR / "storage")))
    DATA_DIR = Path(os.getenv("OCTOPUS_DATA_DIR", str(BASE_DIR / "data")))
    OUTPUT_DIR = Path(os.getenv("OCTOPUS_OUTPUT_DIR", str(BASE_DIR / "output")))
    ASSETS_DIR = BASE_DIR / "assets"
    
    # Meta Graph API Credentials
    IG_USER_ID = os.getenv("INSTAGRAM_USER_ID", "")
    META_ACCESS_TOKEN = os.getenv("META_GRAPH_ACCESS_TOKEN", "")
    META_GRAPH_VERSION = os.getenv("META_GRAPH_API_VERSION", "v21.0")
    INSTAGRAM_USER_ID = IG_USER_ID
    META_GRAPH_ACCESS_TOKEN = META_ACCESS_TOKEN
    META_INSTAGRAM_ACCOUNT_ID = IG_USER_ID
    META_APP_ID = os.getenv("META_APP_ID", "")
    META_APP_SECRET = os.getenv("META_APP_SECRET", "")
    META_REDIRECT_URI = os.getenv("META_REDIRECT_URI", f"{_resolve_public_base_url()}/api/auth/meta/callback")
    
    # LLM Settings (Groq, Ollama, Gemini, OpenAI, Claude, Grok)
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    OLLAMA_API_KEY = os.getenv("OLLAMA_API_KEY", "ollama")
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
    XAI_API_KEY = os.getenv("XAI_API_KEY", "")
    
    # Storage / Public URL (auto-detects Render/Railway HTTPS domains in cloud deployment)
    STORAGE_PROVIDER = os.getenv("STORAGE_PROVIDER", "local_tunnel")
    PUBLIC_BASE_URL = _resolve_public_base_url()

    # Database & Security (Neon Postgres + Fernet Token Encryption + Strict CORS + Dashboard Auth)
    DATABASE_URL = os.getenv("DATABASE_URL", "")
    TOKEN_ENCRYPTION_KEY = os.getenv("TOKEN_ENCRYPTION_KEY", "")
    ALLOWED_ORIGINS = [
        o.strip().rstrip("/")
        for o in os.getenv("ALLOWED_ORIGINS", "").split(",")
        if o.strip()
    ]
    DASHBOARD_API_KEY = os.getenv("DASHBOARD_API_KEY", "").strip()
    
    # Telegram Bot
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
    
    # Proxy & Scraper Settings (Apify Flagship Batched Engine + Free-Tier Controls)
    APIFY_TOKEN = os.getenv("APIFY_TOKEN", "")
    APIFY_RESULTS_PER_PAGE = int(os.getenv("APIFY_RESULTS_PER_PAGE", "3"))
    APIFY_NEWER_THAN = os.getenv("APIFY_NEWER_THAN", "2 days")
    APIFY_SKIP_PINNED = os.getenv("APIFY_SKIP_PINNED", "true").lower() in ("1", "true", "yes")
    APIFY_FREE_TIER_USD = float(os.getenv("APIFY_FREE_TIER_USD", "5.0"))
    APIFY_CACHE_TTL_HOURS = int(os.getenv("APIFY_CACHE_TTL_HOURS", "4"))
    SCRAPER_PROXY = os.getenv("SCRAPER_PROXY", "")
    INSTAGRAM_COOKIES_FILE = os.getenv("INSTAGRAM_COOKIES_FILE", "")
    INSTAGRAM_SESSION_ID = os.getenv("INSTAGRAM_SESSION_ID", "")
    
    # Default active channel
    DEFAULT_CHANNEL_KEY = os.getenv("DEFAULT_CHANNEL", "quantum")

    @classmethod
    def get_channel(cls, key: str = None) -> ChannelProfile:
        return CHANNELS.get(key or cls.DEFAULT_CHANNEL_KEY, CHANNELS["quantum"])

settings = Settings()
