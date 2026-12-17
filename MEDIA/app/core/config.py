from pathlib import Path
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent.parent
STORAGE_DIR = BASE_DIR / "storage"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_name: str = "Media Server"
    app_env: str = "local"
    app_host: str = "0.0.0.0"
    app_port: int = 9000

    incoming_dir: str = str(STORAGE_DIR / "incoming")
    hls_dir: str = str(STORAGE_DIR / "hls")
    frames_dir: str = str(STORAGE_DIR / "frames")
    thumbnails_dir: str = str(STORAGE_DIR / "thumbnails")
    clips_dir: str = str(STORAGE_DIR / "clips")

    ffmpeg_binary: str = "ffmpeg"
    hls_time: int = 2
    hls_list_size: int = 6
    segment_filename: str = "segment_%03d.ts"


    rtmp_host: str = "127.0.0.1"
    rtmp_port: int = 1935
    rtmp_app: str = "stream"

    mediamtx_api_url: str = "http://localhost:9997"
    mediamtx_rtmp_app: str = "live"

    demo_enabled: bool = False
    demo_camera_id: str = "demo"
    demo_stream_key: str = "demo"
    demo_video_path: str = "/app/demo/demo.mp4"
    demo_idle_timeout_seconds: int = 600
    demo_ffmpeg_copy_codecs: bool = True

    instance_id: str = "media-instance-1"
    callback_secret: str
    internal_signature_max_skew_seconds: int = 300
    redis_url: str = "redis://redis:6379/0"
    stream_registry_key_prefix: str = "deepgu:media"
    stream_registry_lock_seconds: int = 10
    stream_delivery_claim_seconds: int = 15
    operation_result_ttl_seconds: int = 86400
    operation_lock_seconds: int = 10
    stream_monitor_interval_seconds: float = 30.0
    callback_retry_base_seconds: float = 1.0
    callback_retry_max_seconds: float = 30.0
    mediamtx_auth_secret: str = ""
    media_token_secret: str = ""
    media_token_algorithm: str = "HS256"
    media_token_issuer: str = "deepgu-backend"
    media_token_audience: str = "mediamtx"
    cors_origins: list[str] = ["http://localhost:5173"]

    @model_validator(mode="after")
    def validate_secrets(self):
        if self.app_env.lower() == "production" and not self.callback_secret.strip():
            raise ValueError("CALLBACK_SECRET must not be empty in production")
        if self.app_env.lower() == "production":
            required_secrets = {
                "MEDIAMTX_AUTH_SECRET": self.mediamtx_auth_secret,
                "MEDIA_TOKEN_SECRET": self.media_token_secret,
            }
            missing = [name for name, value in required_secrets.items() if not value.strip()]
            if missing:
                raise ValueError(f"{', '.join(missing)} must not be empty in production")
        if self.demo_enabled and self.demo_idle_timeout_seconds < 60:
            raise ValueError("DEMO_IDLE_TIMEOUT_SECONDS must be at least 60")
        if self.stream_monitor_interval_seconds < 1:
            raise ValueError("STREAM_MONITOR_INTERVAL_SECONDS must be at least 1")
        if self.callback_retry_base_seconds <= 0:
            raise ValueError("CALLBACK_RETRY_BASE_SECONDS must be greater than 0")
        if self.callback_retry_max_seconds < self.callback_retry_base_seconds:
            raise ValueError(
                "CALLBACK_RETRY_MAX_SECONDS must be greater than or equal to "
                "CALLBACK_RETRY_BASE_SECONDS"
            )
        if self.internal_signature_max_skew_seconds < 30:
            raise ValueError("INTERNAL_SIGNATURE_MAX_SKEW_SECONDS must be at least 30")
        if self.stream_registry_lock_seconds < 5:
            raise ValueError("STREAM_REGISTRY_LOCK_SECONDS must be at least 5")
        if self.stream_delivery_claim_seconds < self.stream_registry_lock_seconds:
            raise ValueError(
                "STREAM_DELIVERY_CLAIM_SECONDS must be greater than or equal to "
                "STREAM_REGISTRY_LOCK_SECONDS"
            )
        if self.operation_result_ttl_seconds < 60:
            raise ValueError("OPERATION_RESULT_TTL_SECONDS must be at least 60")
        if self.operation_lock_seconds < 5:
            raise ValueError("OPERATION_LOCK_SECONDS must be at least 5")
        return self

settings = Settings()
