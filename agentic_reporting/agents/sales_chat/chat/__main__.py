"""``python -m agentic_reporting.agents.sales_chat.chat``: ask one question from the command line."""

import sys

from agentic_reporting.agents.sales_chat.chat.cli import main

if __name__ == "__main__":
    sys.exit(main())
