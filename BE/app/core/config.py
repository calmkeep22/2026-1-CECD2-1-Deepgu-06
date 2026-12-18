from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Deepgu Backend"
    APP_ENV: str = "local"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000

    DB_HOST: str
    DB_PORT: int
    DB_NAME: str
    DB_USER: str
    DB_PASSWORD: str

    media_server_base_url: str = "http://media-server:9000"
    media_server_timeout_seconds: int = 10
    stream_reconcile_enabled: bool = True
    stream_reconcile_interval_seconds: float = 30.0
    stream_reconcile_lock_name: str = "deepgu-stream-reconcile"
    outbox_poll_interval_seconds: float = 1.0
    outbox_batch_size: int = 50
    outbox_lease_seconds: int = 60
    outbox_max_retries: int = 8
    outbox_retry_base_seconds: float = 1.0
    outbox_retry_max_seconds: float = 300.0
    event_publish_idempotency_ttl_seconds: int = 7 * 24 * 60 * 60

    app_base_url: str = "http://localhost:8000"
    callback_secret: str
    internal_signature_max_skew_seconds: int = 300

    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    refresh_cookie_name: str = "deepgu_refresh"
    jwt_issuer: str = "deepgu-backend"
    jwt_audience: str = "deepgu-web"
    login_ip_limit: int = 30
    login_ip_window_seconds: int = 300
    login_pair_limit: int = 8
    login_pair_window_seconds: int = 900
    registration_ip_limit: int = 5
    registration_ip_window_seconds: int = 3600

    media_token_secret: str = ""
    media_token_algorithm: str = "HS256"
    media_token_expire_seconds: int = 15 * 60
    media_publish_token_expire_days: int = 30
    media_token_issuer: str = "deepgu-backend"
    media_token_audience: str = "mediamtx"
    media_rtmp_base_url: str = "rtmp://localhost:1935"

    demo_enabled: bool = False
    demo_user_email: str = "demo@deepgu.local"
    demo_token_expire_minutes: int = 30
    demo_camera_id: str = "demo"

    cors_origins: list[str] = ["https://2026-1-cecd-2-1-deepgu-06.vercel.app", "http://localhost:5173"]
    trust_proxy_headers: bool = False

    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_region: str = "ap-northeast-2"
    s3_bucket_name: str = ""
    s3_presigned_expires: int = 300
    sse_queue_maxsize: int = 100
    event_upload_max_bytes: int = 100 * 1024 * 1024
    thumbnail_upload_max_bytes: int = 10 * 1024 * 1024
    redis_url: str = "redis://redis:6379/0"
    sse_token_expire_seconds: int = 120
    sse_connection_max_seconds: int = 300
    sse_stream_maxlen: int = 10_000
    sse_stream_block_ms: int = 15_000
    sse_stream_read_count: int = 100

    @model_validator(mode="after")
    def validate_secrets(self):
        if not self.jwt_secret_key.strip():
            raise ValueError("JWT_SECRET_KEY must not be empty")
        if self.jwt_expire_minutes < 5:
            raise ValueError("JWT_EXPIRE_MINUTES must be at least 5")
        if self.refresh_token_expire_days < 1:
            raise ValueError("REFRESH_TOKEN_EXPIRE_DAYS must be at least 1")
        if self.login_ip_limit < 1 or self.login_pair_limit < 1 or self.registration_ip_limit < 1:
            raise ValueError("login rate limits must be at least 1")
        if self.APP_ENV.lower() == "production" and not self.callback_secret.strip():
            raise ValueError("CALLBACK_SECRET must not be empty in production")
        if self.internal_signature_max_skew_seconds < 30:
            raise ValueError("INTERNAL_SIGNATURE_MAX_SKEW_SECONDS must be at least 30")
        if self.APP_ENV.lower() == "production" and not self.media_token_secret.strip():
            raise ValueError("MEDIA_TOKEN_SECRET must not be empty in production")
        if self.APP_ENV.lower() == "production" and "localhost" in self.media_rtmp_base_url.lower():
            raise ValueError("MEDIA_RTMP_BASE_URL must use the public media host in production")
        if not self.media_rtmp_base_url.startswith(("rtmp://", "rtmps://")):
            raise ValueError("MEDIA_RTMP_BASE_URL must start with rtmp:// or rtmps://")
        if self.media_token_expire_seconds < 60:
            raise ValueError("MEDIA_TOKEN_EXPIRE_SECONDS must be at least 60")
        if self.media_publish_token_expire_days < 1:
            raise ValueError("MEDIA_PUBLISH_TOKEN_EXPIRE_DAYS must be at least 1")
        if self.sse_queue_maxsize < 1:
            raise ValueError("SSE_QUEUE_MAXSIZE must be at least 1")
        if self.event_upload_max_bytes < 1:
            raise ValueError("EVENT_UPLOAD_MAX_BYTES must be at least 1")
        if self.thumbnail_upload_max_bytes < 1:
            raise ValueError("THUMBNAIL_UPLOAD_MAX_BYTES must be at least 1")
        if not 60 <= self.s3_presigned_expires <= 900:
            raise ValueError("S3_PRESIGNED_EXPIRES must be between 60 and 900 seconds")
        if self.sse_token_expire_seconds < 30:
            raise ValueError("SSE_TOKEN_EXPIRE_SECONDS must be at least 30")
        if self.sse_connection_max_seconds < 60:
            raise ValueError("SSE_CONNECTION_MAX_SECONDS must be at least 60")
        if self.sse_stream_maxlen < 100:
            raise ValueError("SSE_STREAM_MAXLEN must be at least 100")
        if self.sse_stream_block_ms < 1000:
            raise ValueError("SSE_STREAM_BLOCK_MS must be at least 1000")
        if self.sse_stream_read_count < 1:
            raise ValueError("SSE_STREAM_READ_COUNT must be at least 1")
        if self.stream_reconcile_interval_seconds < 1:
            raise ValueError("STREAM_RECONCILE_INTERVAL_SECONDS must be at least 1")
        if self.outbox_poll_interval_seconds <= 0:
            raise ValueError("OUTBOX_POLL_INTERVAL_SECONDS must be greater than 0")
        if self.outbox_batch_size < 1:
            raise ValueError("OUTBOX_BATCH_SIZE must be at least 1")
        if self.outbox_lease_seconds < 10:
            raise ValueError("OUTBOX_LEASE_SECONDS must be at least 10")
        if self.outbox_max_retries < 1:
            raise ValueError("OUTBOX_MAX_RETRIES must be at least 1")
        if self.event_publish_idempotency_ttl_seconds < 3600:
            raise ValueError(
                "EVENT_PUBLISH_IDEMPOTENCY_TTL_SECONDS must be at least 3600"
            )
        if self.demo_enabled and not self.demo_user_email.strip():
            raise ValueError("DEMO_USER_EMAIL must not be empty when demo mode is enabled")
        return self

    @property
    def database_url(self) -> str:
        return URL.create(
            drivername="mysql+pymysql",
            username=self.DB_USER,
            password=self.DB_PASSWORD,
            host=self.DB_HOST,
            port=self.DB_PORT,
            database=self.DB_NAME,
            query={"charset": "utf8mb4"},
        ).render_as_string(hide_password=False)


settings = Settings()
