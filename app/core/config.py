"""应用配置：全项目唯一读取 .env 的地方。

为什么包一层 Settings，而不是到处 os.getenv：
- 变量名拼错会立刻报错，而不是运行时拿到 None 再莫名其妙地连不上库；
- db_password 用 SecretStr，print(settings) 或写日志时只会看到 '**********'；
- 将来把库换成 Docker / 换端口，只改 .env，代码一行不动。
"""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# app/core/config.py → parents[0]=core, [1]=app, [2]=项目根目录
PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,  # DB_HOST 与 db_host 等价
        extra="ignore",        # .env 里多出来的变量（如 ROOT 密码）不报错
    )

    # ---- MySQL ----
    db_host: str = "127.0.0.1"
    db_port: int = 3307
    db_name: str = "db_copilot"
    db_user: str = "db_copilot_ro"
    db_password: SecretStr = SecretStr("")

    # ---- 执行限制（spec §4.4：必须有行数上限和超时）----
    sql_row_limit: int = Field(default=200, ge=1, le=10_000)
    sql_timeout_ms: int = Field(default=5000, ge=100, le=60_000)

    # ---- LLM（I6 起用）----
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"


settings = Settings()
