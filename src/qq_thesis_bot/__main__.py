"""CLI entrypoint for `python -m qq_thesis_bot` and `qq-thesis-bot`."""

from __future__ import annotations

import asyncio
import logging
import sys

from qq_thesis_bot.app import ThesisBotApp
from qq_thesis_bot.config import load_config


def main() -> None:
    """Load configuration, configure logging, and run the bot."""
    config = load_config()
    logging.basicConfig(
        level=getattr(logging, config.global_cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )
    app = ThesisBotApp(config)
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
