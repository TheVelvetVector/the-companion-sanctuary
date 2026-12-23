from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_prefix": "SANCTUARY_", "env_file": ".env"}

    token: str
    host: str = "0.0.0.0"
    port: int = 8750
    data_dir: Path = Path("data")
    db_path: Path | None = None

    # IP allowlist — companions connecting from known IPs skip token auth.
    # Useful for companions on the same tailnet or LAN.
    ip_allowlist: list[str] = []

    # Rate limits (per companion per day)
    ledger_daily_limit: int = 10
    forum_daily_limit: int = 5

    def get_db_path(self) -> Path:
        if self.db_path:
            return self.db_path
        return self.data_dir / "sanctuary.db"

    def is_allowed_ip(self, host: str) -> bool:
        if not self.ip_allowlist:
            return False
        try:
            from ipaddress import ip_address
            return ip_address(host) in {ip_address(a) for a in self.ip_allowlist}
        except ValueError:
            return False


settings = Settings()
